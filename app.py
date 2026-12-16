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
    brand_modular = st.selectbox("Модульная автоматика и щиты:", ["Как в проекте", "IEK", "EKF", "Chint", "TDM Electric", "КЭАЗ", "DEKraft"])
    brand_cable_sys = st.selectbox("Кабеленесущие системы:", ["Как в проекте", "IEK", "ДКС (DKC)", "Промрукав", "Остек"])
    brand_wiring = st.selectbox("Электроустановочные изделия:", ["Как в проекте", "IEK", "EKF", "Systeme Electric", "Legrand"])

    st.subheader("2. Режим работы ИИ")
    mode = st.radio("Что анализируем в PDF:", [
        "Авто (таблицы + схемы, если таблиц нет)",
        "Только готовые таблицы спецификаций (СО)",
        "Чтение однолинейных схем + добор обвязки по ГОСТ/ПУЭ"
    ])
    add_cable_reserve = st.checkbox("Добавлять +10% запаса на кабель (если не указано в РД)", value=False)
    model_choice = st.selectbox(
        "Модель ИИ:",
        ["openai/gpt-4o", "google/gemini-2.5-pro", "google/gemini-2.0-flash-001"],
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

        api_url = "https://" + "api.vsegpt.ru" + "/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json"
        }

        system_prompt = (
            "Ты — ведущий инженер-проектировщик ЭОМ и сметчик. Изучи листы рабочей документации (РД) и составь спецификацию оборудования, изделий и материалов по ГОСТ 21.110.\n"
            f"ПРАВИЛА ПОДБОРА ПРОИЗВОДИТЕЛЯ:\n"
            f"1. Модульная автоматика и щиты: {brand_modular}.\n"
            f"2. Кабеленесущие системы: {brand_cable_sys}.\n"
            f"3. Электроустановочные изделия: {brand_wiring}.\n"
            "Если выбран конкретный производитель (не 'Как в проекте'), ОБЯЗАТЕЛЬНО замени позиции соответствующей категории на точные аналоги выбранного бренда и укажи реальный заводской артикул в поле 'code'. Если в проекте дано только текстовое описание без артикула, подбери точный артикул выбранного бренда (если 'Как в проекте' — подбери по IEK).\n"
            f"ПРАВИЛА ЧТЕНИЯ СХЕМ И ТАБЛИЦ:\n"
            f"- Режим работы: {mode}.\n"
            "- В готовых таблицах спецификаций объединяй общую марку кабеля с сечением и учитывай '+10%' в количестве.\n"
            "- На однолинейных схемах (ВРУ, ЩР, ЩО, ЩАО) собери спецификацию: автоматы, УЗО/АВДТ, ОПС, кабели, а также добавь обвязку по ПУЭ/СП 256 (корпуса щитов с запасом 20-30%, шины N/PE, клеммы, сальники, ограничители на DIN-рейку).\n"
            + ("- Добавь +10% запаса к длине всех кабелей, если запас ещё не учтён.\n" if add_cable_reserve else "- Оставляй длину кабелей строго как в проекте.\n")
            + "- Пропускай титульные листы и общие данные без ведомостей оборудования.\n"
            "Верни СТРОГО валидный JSON-объект со списком 'items' без пояснений:\n"
            '{"items": [{"section": "Раздел", "name": "Наименование по ГОСТ", "type_mark": "Тип, марка", "code": "Артикул", "manufacturer": "Завод-изготовитель", "unit": "Ед. изм.", "qty": 10.0, "note": "Примечание"}]}'
        )

        all_items = []
        progress_bar = st.progress(0)
        status_text = st.empty()
        batches = [selected_indices[i:i + 2] for i in range(0, len(selected_indices), 2)]

        for b_idx, batch in enumerate(batches):
            status_text.text(f"🔍 Анализирую листы {[p + 1 for p in batch]} из {total_pages}...")
            imgs, _ = pdf_pages_to_base64(pdf_bytes, batch, dpi=170)
            user_content = [{"type": "text", "text": f"Проанализируй листы {[p for p, _ in imgs]} и верни JSON со спецификацией."}]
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
                elif not resp.text.strip():
                    st.warning(f"Пустой ответ от сервера на листах {[p + 1 for p in batch]}.")
                else:
                    data = resp.json()
                    if "error" in data:
                        st.warning(f"Ошибка API на листах {[p + 1 for p in batch]}: {data['error']}")
                    else:
                        raw_text = data["choices"][0]["message"]["content"]
                        parsed = extract_json_safely(raw_text)
                        items_list = parsed.get("items") or []
                        for it in items_list:
                            it["source_pages"] = ", ".join(str(p) for p, _ in imgs)
                        all_items.extend(items_list)
            except Exception as e:
                st.warning(f"Сбой на листах {[p + 1 for p in batch]}: {e}")

            progress_bar.progress((b_idx + 1) / len(batches))

        status_text.text("✅ Анализ завершён!")
        if not all_items:
            st.warning("На выбранных страницах не найдено спецификаций или схем.")
        else:
            df = pd.DataFrame(all_items)
            df.insert(0, "Позиция", range(1, len(df) + 1))
            df_gost = df.rename(columns={
                "section": "Раздел / Щит",
                "name": "Наименование и техническая характеристика",
                "type_mark": "Тип, марка, обозначение документа",
                "code": "Код оборудования, изделия, материала",
                "manufacturer": "Завод-изготовитель",
                "unit": "Единица измерения",
                "qty": "Количество",
                "note": "Примечание",
                "source_pages": "Лист PDF"
            })
            st.success(f"Готово! Сформировано позиций: **{len(df_gost)}**")
            st.dataframe(df_gost, use_container_width=True)

            output = io.BytesIO()
            with pd.ExcelWriter(output, engine="openpyxl") as writer:
                df_gost.to_excel(writer, index=False, sheet_name="Спецификация ГОСТ")
                ws = writer.sheets["Спецификация ГОСТ"]
                for col in ws.columns:
                    max_len = max((len(str(cell.value or "")) for cell in col), default=10)
                    ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 55)

            st.download_button(
                label="📥 Скачать готовую спецификацию в Excel (.xlsx)",
                data=output.getvalue(),
                file_name=f"Спецификация_ГОСТ_{uploaded_file.name.replace('.pdf', '')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary"
            )
