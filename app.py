import io
import re
import json
import base64
import requests
import fitz
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Генератор спецификаций РД (ГОСТ)", page_icon="⚡", layout="wide")
st.title("⚡ ИИ-Генератор спецификаций из РД по ГОСТ 21.110")

with st.sidebar:
    st.header("⚙️ Настройки")
    default_key = st.secrets.get("VSEGPT_API_KEY", "") if "VSEGPT_API_KEY" in st.secrets else ""
    api_key = st.text_input("API-ключ VseGPT", value=default_key, type="password")
    st.subheader("1. Выбор производителей")
    brand_modular = st.selectbox("Автоматика и щиты:", ["Как в проекте", "EKF", "IEK", "Chint", "TDM Electric", "КЭАЗ", "DEKraft"])
    brand_cable_sys = st.selectbox("Кабеленесущие системы:", ["Как в проекте", "EKF", "IEK", "ДКС (DKC)", "Промрукав", "Остек"])
    brand_wiring = st.selectbox("Электроустановочные изделия:", ["Как в проекте", "EKF", "IEK", "Systeme Electric", "Legrand"])
    brand_lights = st.selectbox("Светотехника:", ["Как в проекте", "IEK", "EKF", "Световые Технологии", "Varton", "Jazzway"])
    st.subheader("2. Режим работы")
    mode = st.radio("Режим анализа:", ["Авто (таблицы + схемы)", "Только таблицы спецификаций", "Однолинейные схемы + обвязка ПУЭ/СП"])
    add_reserve = st.checkbox("Добавить +10% запаса на кабель", value=False)
    model_choice = st.selectbox("Модель ИИ:", ["openai/gpt-4o", "openai/gpt-4o-mini", "google/gemini-2.5-pro"], index=0)

def pdf_to_b64(pdf_bytes, indices):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    res = []
    for i in indices:
        if 0 <= i < len(doc):
            pix = doc[i].get_pixmap(dpi=170)
            res.append((i + 1, base64.b64encode(pix.tobytes("png")).decode("utf-8")))
    return res

def parse_pages(s, max_p):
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

def call_llm(url, headers, model, messages):
    r = requests.post(url, headers=headers, json={"model": model, "messages": messages, "temperature": 0.1}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    txt = r.json()["choices"][0]["message"]["content"]
    m = re.search(r'\{.*\}', txt, re.DOTALL)
    if not m:
        raise ValueError("Ответ ИИ не содержит JSON")
    return json.loads(m.group(0))

uploaded = st.file_uploader("Загрузите PDF рабочей документации", type=["pdf"])

if uploaded is not None:
    pdf_bytes = uploaded.read()
    total_pages = len(fitz.open(stream=pdf_bytes, filetype="pdf"))
    st.info(f"Файл: {uploaded.name} | Страниц: {total_pages}")
    c1, c2 = st.columns(2)
    with c1:
        r_mode = st.radio("Листы:", ["Все страницы", "Указать вручную"])
    with c2:
        p_str = st.text_input("Диапазон (напр. 6-10, 21-26)", value=f"21-{total_pages}" if total_pages >= 21 else f"1-{total_pages}") if r_mode == "Указать вручную" else f"1-{total_pages}"
    selected = parse_pages(p_str, total_pages)

    if st.button("🚀 Сформировать спецификацию", type="primary"):
        if not api_key:
            st.error("Введите API-ключ VseGPT!")
            st.stop()
        if not selected:
            st.error("Неверные номера страниц.")
            st.stop()

        url = "https://" + "api.vsegpt.ru" + "/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"}

        # ЭТАП 1: Извлечение исходных данных из чертежей/таблиц
        extract_prompt = (
            "Ты инженер-проектировщик ЭОМ. Извлеки позиции оборудования и материалов из листов РД по ГОСТ 21.110. "
            f"РЕЖИМ: {mode}. В таблицах объединяй марку кабеля с сечением и учитывай +10% в количестве. "
            "На однолинейных схемах собирай автоматы, УЗО, кабели и обвязку щитов (корпус с запасом 20%, шины, клеммы, сальники, DIN-рейки). "
            + ("Добавь +10% запаса на кабели. " if add_reserve else "")
            + 'Верни СТРОГО JSON: {"items": [{"category": "modular/cable_sys/wiring/lights/cable", "section": "Раздел", "name": "Наименование", "orig_type": "Тип/марка в проекте", "orig_code": "Артикул в проекте", "orig_brand": "Производитель в проекте", "unit": "Ед.изм.", "qty": 1.0, "note": "Примечание"}]}'
        )

        raw_items = []
        bar = st.progress(0)
        stat = st.empty()
        batches = [selected[i:i + 2] for i in range(0, len(selected), 2)]

        for idx, batch in enumerate(batches):
            stat.text(f"Этап 1/2: Чтение листов {[p + 1 for p in batch]}...")
            imgs = pdf_to_b64(pdf_bytes, batch)
            content = [{"type": "text", "text": f"Извлеки позиции с листов {[p for p, _ in imgs]}."}]
            for _, b64 in imgs:
                content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"}})
            try:
                parsed = call_llm(url, headers, model_choice, [{"role": "system", "content": extract_prompt}, {"role": "user", "content": content}])
                items = parsed.get("items") or []
                for it in items:
                    it["source_pages"] = ", ".join(str(p) for p, _ in imgs)
                raw_items.extend(items)
            except Exception as e:
                st.warning(f"Сбой чтения на листах {[p + 1 for p in batch]}: {e}")
            bar.progress((idx + 1) / len(batches))

        if not raw_items:
            st.warning("Позиции не найдены.")
            st.stop()

        # ЭТАП 2: Жёсткий инженерный переподбор аналогов и артикулов
        need_replace = any(b != "Как в проекте" for b in [brand_modular, brand_cable_sys, brand_wiring, brand_lights])
        final_items = []

        if not need_replace:
            for it in raw_items:
                final_items.append({
                    "section": it.get("section", ""),
                    "name": it.get("name", ""),
                    "type_mark": it.get("orig_type", ""),
                    "code": it.get("orig_code", ""),
                    "manufacturer": it.get("orig_brand", ""),
                    "orig_ref": f"{it.get('orig_brand', '')} {it.get('orig_code', '')}".strip(),
                    "unit": it.get("unit", ""),
                    "qty": it.get("qty", 0),
                    "note": it.get("note", ""),
                    "source_pages": it.get("source_pages", "")
                })
        else:
            stat.text("Этап 2/2: Инженерный переподбор артикулов под выбранных производителей...")
            replace_prompt = (
                "Ты ведущий инженер-комплектатор ЭОМ. Тебе дан список позиций из проекта. "
                f"Целевые бренды: модульная автоматика и щиты (modular) -> {brand_modular}; "
                f"кабеленесущие системы (cable_sys) -> {brand_cable_sys}; "
                f"электроустановочные изделия (wiring) -> {brand_wiring}; "
                f"светотехника (lights) -> {brand_lights}; кабели (cable) -> оставлять по ГОСТ. "
                "ПРАВИЛА ЗАМЕНЫ:\n"
                "1. Если для категории позиции выбран конкретный бренд (не 'Как в проекте'), СТРОГО ЗАПРЕЩЕНО оставлять старый артикул и серию (например, артикулы IEK вида MVA, MDV, YKM, BNN, BRP и др. при выборе EKF)!\n"
                "2. Подбери реальную серию и заводской артикул выбранного бренда (например, для EKF: серии PROxima / AVERES, артикулы mcb4763-..., elcb-..., avdt-..., щиты ЩРН/ЩРВ PROxima, кабель-каналы/трубы EKF).\n"
                "3. Если точный артикул аналога не удаётся определить однозначно, укажи серию нового бренда и напиши в code: 'Уточнить по каталогу " + brand_modular + "', но НИКОГДА не копируй артикул старого производителя!\n"
                'Верни СТРОГО JSON: {"items": [{"idx": 0, "type_mark": "Новая серия/марка", "code": "Новый артикул", "manufacturer": "Новый бренд", "note": "Аналог вместо [старый артикул]"}]}'
            )

            # Переподбираем пачками по 25 позиций, чтобы ИИ не уставал
            chunk_size = 25
            for c_start in range(0, len(raw_items), chunk_size):
                chunk = raw_items[c_start:c_start + chunk_size]
                slim_chunk = [{"idx": i, "cat": it.get("category"), "name": it.get("name"), "type": it.get("orig_type"), "code": it.get("orig_code"), "brand": it.get("orig_brand")} for i, it in enumerate(chunk)]
                try:
                    rep_res = call_llm(url, headers, model_choice, [
                        {"role": "system", "content": replace_prompt},
                        {"role": "user", "content": json.dumps(slim_chunk, ensure_ascii=False)}
                    ])
                    rep_map = {r["idx"]: r for r in (rep_res.get("items") or []) if "idx" in r}
                except Exception as e:
                    st.warning(f"Ошибка переподбора пачки {c_start}: {e}")
                    rep_map = {}

                for i, it in enumerate(chunk):
                    r = rep_map.get(i, {})
                    new_code = r.get("code") or it.get("orig_code", "")
                    new_brand = r.get("manufacturer") or it.get("orig_brand", "")
                    # Страховка: если ИИ всё же оставил старый артикул при смене бренда — помечаем явно
                    if new_code and new_code == it.get("orig_code") and new_brand != it.get("orig_brand"):
                        new_code = f"Подбор {new_brand} (требует проверки)"
                    final_items.append({
                        "section": it.get("section", ""),
                        "name": it.get("name", ""),
                        "type_mark": r.get("type_mark") or it.get("orig_type", ""),
                        "code": new_code,
