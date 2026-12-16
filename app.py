import io
import re
import json
import base64
import requests
import fitz
import pandas as pd
import streamlit as st

st.set_page_config(page_title="ИИ-Генератор спецификаций РД (ГОСТ)", page_icon="⚡", layout="wide")
st.title("⚡ ИИ-Генератор спецификаций из РД по ГОСТ 21.110")
st.markdown("Загрузите PDF проекта (таблицы, сканы, текстовые описания или однолинейные схемы), выберите производителя и получите готовую спецификацию в Excel.")

with st.sidebar:
    st.header("⚙️ Параметры расчёта")
    default_key = st.secrets.get("VSEGPT_API_KEY", "") if "VSEGPT_API_KEY" in st.secrets else ""
    api_key = st.text_input("API-ключ VseGPT", value=default_key, type="password")

    st.subheader("1. Выбор производителей")
    brand_modular = st.selectbox("Модульная автоматика, силовые аппараты и щиты:", ["Как в проекте", "EKF", "IEK", "Chint", "TDM Electric", "КЭАЗ", "DEKraft"])
    brand_cable_sys = st.selectbox("Кабеленесущие системы (лотки, гофра, кабель-каналы):", ["Как в проекте", "EKF", "IEK", "ДКС (DKC)", "Промрукав", "Остек"])
    brand_wiring = st.selectbox("Электроустановочные изделия и коробки:", ["Как в проекте", "EKF", "IEK", "Systeme Electric", "Legrand"])
    brand_lights = st.selectbox("Светотехника (светильники, табло):", ["Как в проекте", "IEK", "EKF", "Световые Технологии", "Varton", "Jazzway"])

    st.subheader("2. Режим работы ИИ")
    mode = st.radio("Что анализируем в PDF:", [
        "Авто (таблицы + схемы, если таблиц нет)",
        "Только готовые таблицы спецификаций (СО)",
        "Чтение однолинейных схем + добор обвязки по ГОСТ/ПУЭ"
    ])
    add_cable_reserve = st.checkbox("Добавлять +10% запаса на кабель (если не указано в РД)", value=False)
    model_choice = st.selectbox(
        "Модель ИИ:",
        ["google/gemini-2.0-flash-001", "openai/gpt-4o", "google/gemini-2.5-pro"],
        index=0
    )

def pdf_pages_to_base64(pdf_bytes, page_indices, dpi=170):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    images = []
    for idx in page_indices:
        if 0 <= idx < len(doc):
            pix = doc[idx].get_pixmap(dpi=dpi)
            b64 = base64.b64encode(pix.tobytes("png")).decode("utf-8")
            images.append((idx + 1, b64))
    return images, len(doc)

def extract_json_safely(raw_text):
    text = raw_text.strip()
    match = re.search(r'\{.*\}', text, re.DOTALL)
    if match:
        return json.loads(match.group(0))
    raise ValueError(f"Ответ нейросети не содержит JSON: {text[:250]}")

uploaded_file = st.file_uploader("Перетащите PDF-файл рабочей документации сюда", type=["pdf"])

if uploaded_file is not None:
    pdf_bytes = uploaded_file.read()
    total_pages = len(fitz.open(stream=pdf_bytes, filetype="pdf"))
    st.info(f"📄 Загружен файл: **{uploaded_file.name}** | Всего страниц: **{total_pages}**")

    col1, col2 = st.columns(2)
    with col1:
        page_range_mode = st.radio("Какие страницы обрабатывать?", ["Все страницы автоматически", "Указать номера страниц вручную"])
    with col2:
        pages_str = st.text_input("Номера страниц (например: 6-10, 21-26)", value=f"21-{total_pages}" if total_pages >= 21 else f"1-{total_pages}") if page_range_mode == "Указать номера страниц вручную" else f"1-{total_pages}"

    def parse_page_ranges(s, max_p):
        pages = set()
        for part in s.split(","):
            part = part.strip()
            if "-" in part:
                a, b = part.split("-", 1)
                if a.isdigit() and b.isdigit():
                    for p in range(int(a), int(b) + 1):
                        if 1 <= p <= max_p:
                            pages.add(p - 1)
            elif part.isdigit() and 1 <= int(part) <= max_p:
                pages.add(int(part) - 1)
        return sorted(list(pages))

    selected_indices = parse_page_ranges(pages_str, total_pages)

    if st.button("🚀 Сформировать спецификацию по ГОСТ", type="primary"):
        if not api_key:
            st.error("Введите API-ключ VseGPT в левой панели!")
            st.stop()
        if not selected_indices:
            st.error("Не выбрано ни одной корректной страницы.")
            st.stop()

        api_url = "https://vsegpt.ru" + "/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json"
        }

        brand_rules = []
        if brand_modular != "Как в проекте":
            brand_rules.append(f"- ДЛЯ ВСЕЙ МОДУЛЬНОЙ АВТОМАТИКИ, РУБИЛЬНИКОВ, КОНТАКТОРОВ, УЗО, АВДТ, ОПС, ШИН И ЩИТОВ: ЗАПРЕЩЕНО оставлять исходный бренд (IEK и др.)! Обязательно переподбери полный функциональный аналог бренда **{brand_modular}**, впиши **{brand_modular}** в поле 'manufacturer', а в 'type_mark' и 'code' укажи серию и реальный заводской артикул **{brand_modular}** (например, для EKF: серии PROxima / AVERES, артикулы вида mcb4763-..., elcb-..., avdt-..., щиты ЩРН/ЩРВ PROxima).")
        if brand_cable_sys != "Как в проекте":
            brand_rules.append(f"- ДЛЯ ВСЕХ КАБЕЛЕНЕСУЩИХ СИСТЕМ (лотки, крышки, консоли, гофротрубы, гладкие трубы, кабель-каналы, клипсы, скобы, коробки): ЗАПРЕЩЕНО оставлять исходный бренд! Переподбери аналог бренда **{brand_cable_sys}**, впиши **{brand_cable_sys}** в 'manufacturer' и укажи реальный артикул **{brand_cable_sys}**.")
        if brand_wiring != "Как в проекте":
            brand_rules.append(f"- ДЛЯ ЭЛЕКТРОУСТАНОВОЧНЫХ ИЗДЕЛИЙ (розетки, выключатели, распаячные коробки): ЗАПРЕЩЕНО оставлять исходный бренд! Переподбери аналог бренда **{brand_wiring}**, впиши **{brand_wiring}** в 'manufacturer' и укажи реальный артикул **{brand_wiring}**.")
        if brand_lights != "Как в проекте":
            brand_rules.append(f"- ДЛЯ СВЕТИЛЬНИКОВ И АВАРИЙНЫХ ТАБЛО: ЗАПРЕЩЕНО оставлять исходный бренд! Переподбери аналог бренда **{brand_lights}**, впиши **{brand_lights}** в 'manufacturer' и укажи реальный артикул **{brand_lights}**.")

        brand_block = "\n".join(brand_rules) if brand_rules else "- Оставляй производителей и артикулы как в проекте (если артикул в проекте не указан, подбери по IEK)."

        system_prompt = (
            "Ты — ведущий инженер-проектировщик ЭОМ и специалист по комплектации. Твоя задача — извлечь позиции из РД и выполнить ПЕРЕПОДБОР ОБОРУДОВАНИЯ на выбранных пользователем производителей по ГОСТ 21.110.\n\n"
            "КРИТИЧЕСКИ ВАЖНОЕ ПРАВИЛО ЗАМЕНЫ ПРОИЗВОДИТЕЛЯ (ВЫПОЛНЯТЬ В ПЕРВУЮ ОЧЕРЕДЬ):\n"
            f"{brand_block}\n"
            "В колонке 'note' для каждой заменённой позиции напиши: 'Аналог вместо [исходный артикул/бренд из проекта]'. Кабельную продукцию (ВВГнг и др.) оставляй по ГОСТ без привязки к бренду модульки.\n\n"
            "ПРАВИЛА ЧТЕНИЯ СХЕМ И ТАБЛИЦ:\n"
            f"- Режим работы: {mode}.\n"
            "- В готовых таблицах спецификаций объединяй общую марку кабеля (например, ВВГнг(А)-LSLTx-0,66) с его сечением (например, 3х1,5) и учитывай '+10%' в количестве.\n"
            "- На однолинейных схемах (ВРУ, ЩР, ЩО, ЩАО) собери полную спецификацию: вводные и отходящие аппараты, УЗО/АВДТ, ОПС, кабели, а также добавь обвязку по ПУЭ/СП 256 (корпуса щитов с запасом модулей 20-30%, шины N/PE, клеммы, сальники, ограничители на DIN-рейку).\n"
            + ("- Добавь +10% запаса к длине всех кабелей, если запас ещё не учтён.\n" if add_cable_reserve else "- Оставляй длину кабелей строго как в проекте.\n")
            + "- Пропускай титульные листы и общие данные без ведомостей оборудования.\n\n"
            "Верни СТРОГО валидный JSON-объект со списком 'items' без пояснений:\n"
            '{"items": [{"section": "Раздел", "name": "Наименование по ГОСТ", "type_mark": "Тип, марка выбранного бренда", "code": "Точный артикул выбранного бренда", "manufacturer": "Выбранный завод-изготовитель", "unit": "Ед. изм.", "qty": 10.0, "note": "Примечание"}]}'
        )

        all_items = []
        progress_bar = st.progress(0)
        status_text = st.empty()
        batches = [selected_indices[i:i + 2] for i in range(0, len(selected_indices), 2)]

        for b_idx, batch in enumerate(batches):
            status_text.text(f"🔍 Анализирую и переподбираю листы {[p + 1 for p in batch]} из {total_pages}...")
            imgs, _ = pdf_pages_to_base64(pdf_bytes, batch, dpi=170)
            user_content = [
                {
                    "type": "text",
                    "text": (
                        f"Проанализируй листы {[p for p, _ in imgs]}. "
                        f"ОБЯЗАТЕЛЬНО примени правила замены брендов: Модулька/щиты = {brand_modular}, Кабеленесущие = {brand_cable_sys}, ЭУИ = {brand_wiring}, Свет = {brand_lights}. "
                        "Не копируй старые артикулы IEK, если выбран другой бренд!"
                    )
                }
            ]
            for _, b64_img in imgs:
                user_content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}", "detail": "high"}})

            payload = {
                "model": model_choice,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content}
                ],
                "temperature": 0.1
            }

            try:
                resp = requests.post(api_url, headers=headers, json=payload, timeout=120)
                if resp.status_code != 200:
                    st.warning(f"Ошибка сервера ({resp.status_code}) на листах {[p + 1 for p in batch]}: {resp.text[:300]}")
                else:
                    data = resp.json()
                    if "error" in data:
                        st.warning(f"Ошибка API на листах {[p + 1 for p in batch]}: {data['error']}")
                    else:
                        raw_text = data["choices"][0]["message"]["content"]
                        parsed = extract_json_safely(raw_text)
                        items_list = parsed.get("items") or []
                        for it in items_list:
