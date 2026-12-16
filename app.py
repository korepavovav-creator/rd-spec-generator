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
    model_choice = st.selectbox("Модель ИИ:", ["google/gemini-2.0-flash-001", "openai/gpt-4o", "google/gemini-2.5-pro"], index=0)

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

        rules = []
        if brand_modular != "Как в проекте":
            rules.append(f"Автоматику, УЗО, АВДТ, ОПС, рубильники, контакторы, шины и щиты ОБЯЗАТЕЛЬНО замени на бренд {brand_modular} с реальными артикулами {brand_modular} (не оставляй IEK!).")
        if brand_cable_sys != "Как в проекте":
            rules.append(f"Лотки, гофру, трубы, кабель-каналы и крепеж ОБЯЗАТЕЛЬНО замени на бренд {brand_cable_sys} с реальными артикулами {brand_cable_sys}.")
        if brand_wiring != "Как в проекте":
            rules.append(f"Розетки, выключатели и коробки ОБЯЗАТЕЛЬНО замени на бренд {brand_wiring} с реальными артикулами {brand_wiring}.")
        if brand_lights != "Как в проекте":
            rules.append(f"Светильники и табло ОБЯЗАТЕЛЬНО замени на бренд {brand_lights} с реальными артикулами {brand_lights}.")
        rules_text = " ".join(rules) if rules else "Оставляй производителей как в проекте (если артикул не указан, подбери по IEK)."

        sys_prompt = (
            "Ты ведущий инженер-проектировщик ЭОМ. Составь спецификацию по ГОСТ 21.110. "
            f"ЗАМЕНА БРЕНДА: {rules_text} В поле note для замен пиши: Аналог вместо [исходный артикул]. Кабели оставляй по ГОСТ. "
            f"РЕЖИМ: {mode}. В таблицах объединяй марку кабеля с сечением и учитывай +10% в количестве. "
            "На однолинейных схемах собирай автоматы, УЗО, кабели и обвязку щитов (корпус с запасом 20%, шины, клеммы, сальники, DIN-рейки). "
            + ("Добавь +10% запаса на кабели. " if add_reserve else "")
            + 'Верни СТРОГО JSON без пояснений: {"items": [{"section": "Раздел", "name": "Наименование", "type_mark": "Тип/марка", "code": "Артикул", "manufacturer": "Производитель", "unit": "Ед.изм.", "qty": 1.0, "note": "Примечание"}]}'
        )

        all_items = []
        bar = st.progress(0)
        stat = st.empty()
        batches = [selected[i:i + 2] for i in range(0, len(selected), 2)]

        for idx, batch in enumerate(batches):
            stat.text(f"Обработка листов {[p + 1 for p in batch]}...")
            imgs = pdf_to_b64(pdf_bytes, batch)
            content = [{"type": "text", "text": f"Листы {[p for p, _ in imgs]}. Примени замену: Модулька={brand_modular}, Лотки/трубы={brand_cable_sys}, ЭУИ={brand_wiring}, Свет={brand_lights}."}]
            for _, b64 in imgs:
                content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"}})

            try:
                r = requests.post(url, headers=headers, json={"model": model_choice, "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": content}], "temperature": 0.1}, timeout=120)
                if r.status_code != 200:
                    st.warning(f"Ошибка HTTP {r.status_code}: {r.text[:200]}")
                else:
                    txt = r.json()["choices"][0]["message"]["content"]
                    m = re.search(r'\{.*\}', txt, re.DOTALL)
                    if m:
                        items = json.loads(m.group(0)).get("items") or []
                        for it in items:
                            it["source_pages"] = ", ".join(str(p) for p, _ in imgs)
                        all_items.extend(items)
            except Exception as e:
                st.warning(f"Сбой на листах {[p + 1 for p in batch]}: {e}")
            bar.progress((idx + 1) / len(batches))

        stat.text("Готово!")
        if not all_items:
            st.warning("Позиции не найдены.")
        else:
            df = pd.DataFrame(all_items)
            df.insert(0, "Позиция", range(1, len(df) + 1))
            df = df.rename(columns={"section": "Раздел", "name": "Наименование", "type_mark": "Тип, марка", "code": "Артикул", "manufacturer": "Производитель", "unit": "Ед. изм.", "qty": "Кол-во", "note": "Примечание", "source_pages": "Лист"})
            st.success(f"Позиций: {len(df)}")
            st.dataframe(df, use_container_width=True)
            out = io.BytesIO()
            with pd.ExcelWriter(out, engine="openpyxl") as w:
                df.to_excel(w, index=False, sheet_name="Спецификация")
            st.download_button("📥 Скачать Excel (.xlsx)", data=out.getvalue(), file_name=f"Спека_{uploaded.name}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
