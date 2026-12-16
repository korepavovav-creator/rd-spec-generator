import io
import re
import json
import base64
import requests
import fitz
import docx
import pandas as pd
import streamlit as st
from streamlit_paste_button import paste_image_button

st.set_page_config(page_title="Генератор спецификаций РД (ГОСТ)", page_icon="⚡", layout="wide")
st.title("⚡ ИИ-Генератор спецификаций из РД по ГОСТ 21.110")
st.markdown("Загрузите **PDF, фото/скриншоты, Excel или Word**, либо вставьте скриншот из буфера обмена.")

with st.sidebar:
    st.header("⚙️ Настройки")
    default_key = st.secrets.get("VSEGPT_API_KEY", "") if "VSEGPT_API_KEY" in st.secrets else ""
    api_key = st.text_input("API-ключ VseGPT", value=default_key, type="password")
    st.subheader("1. Выбор производителей")
    b_mod = st.selectbox("Автоматика и щиты:", ["Как в проекте", "EKF", "IEK", "Chint", "TDM Electric", "КЭАЗ", "DEKraft"])
    b_cab = st.selectbox("Кабеленесущие системы:", ["Как в проекте", "EKF", "IEK", "ДКС (DKC)", "Промрукав", "Остек"])
    b_wir = st.selectbox("Электроустановочные изделия:", ["Как в проекте", "EKF", "IEK", "Systeme Electric", "Legrand"])
    b_lgt = st.selectbox("Светотехника:", ["Как в проекте", "IEK", "EKF", "Световые Технологии", "Varton", "Jazzway"])
    st.subheader("2. Режим работы")
    mode = st.radio("Режим анализа:", ["Авто (таблицы + схемы)", "Только таблицы спецификаций", "Однолинейные схемы + обвязка ПУЭ/СП"])
    add_res = st.checkbox("Добавить +10% запаса на кабель", value=False)
    model_choice = st.selectbox("Модель ИИ:", ["openai/gpt-4o", "openai/gpt-4o-mini", "google/gemini-2.5-pro"], index=0)

def parse_pages(s, max_p):
    pages = set()
    for part in s.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if a.isdigit() and b.isdigit():
                pages.update(p - 1 for p in range(int(a), int(b) + 1) if 1 <= p <= max_p)
        elif part.isdigit() and 1 <= int(part) <= max_p:
            pages.add(int(part) - 1)
    return sorted(list(pages))

def call_llm(url, headers, model, messages):
    r = requests.post(url, headers=headers, json={"model": model, "messages": messages, "temperature": 0.1}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    m = re.search(r'\{.*\}', r.json()["choices"][0]["message"]["content"], re.DOTALL)
    if not m:
        raise ValueError("Ответ ИИ не содержит JSON")
    return json.loads(m.group(0))

def read_excel_text(file_bytes, filename):
    xls = pd.ExcelFile(io.BytesIO(file_bytes))
    parts = [f"=== Файл Excel: {filename} ==="]
    for sheet in xls.sheet_names:
        df = xls.parse(sheet).dropna(how="all")
        if not df.empty:
            parts.append(f"--- Лист: {sheet} ---\n" + df.to_csv(index=False))
    return "\n".join(parts)

def read_docx_text(file_bytes, filename):
    doc = docx.Document(io.BytesIO(file_bytes))
    parts = [f"=== Файл Word: {filename} ==="]
    for p in doc.paragraphs:
        if p.text.strip():
            parts.append(p.text.strip())
    for t in doc.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip().replace("\n", " ") for c in row.cells))
    return "\n".join(parts)

# Блок загрузки: перетаскивание любых файлов + вставка скриншота из буфера
c_up, c_paste = st.columns([2, 1])
with c_up:
    uploaded_files = st.file_uploader(
        "Перетащите сюда любые файлы (PDF, картинки, Excel, Word)",
        type=["pdf", "png", "jpg", "jpeg", "webp", "xlsx", "xls", "csv", "docx"],
        accept_multiple_files=True
    )
with c_paste:
    st.write("Или вставьте скриншот:")
    paste_result = paste_image_button(
        label="📋 Вставить из буфера (Ctrl+V)",
        background_color="#FF4B4B",
        text_color="#FFFFFF",
        errors="ignore"
    )

# Собираем задачи для обработки (картинки и текстовые таблицы)
image_tasks = []  # список (метка_источника, base64_png)
text_tasks = []   # список (метка_источника, текст_таблицы)

if paste_result and paste_result.image_data is not None:
    buf = io.BytesIO()
    paste_result.image_data.save(buf, format="PNG")
    b64_paste = base64.b64encode(buf.getvalue()).decode("utf-8")
    image_tasks.append(("Скриншот из буфера", b64_paste))
    st.image(paste_result.image_data, caption="Скриншот из буфера готов к расчёту", width=350)

if uploaded_files:
    for uf in uploaded_files:
        ext = uf.name.split(".")[-1].lower()
        f_bytes = uf.read()
        if ext == "pdf":
            doc = fitz.open(stream=f_bytes, filetype="pdf")
            tp = len(doc)
            st.info(f"📄 PDF: **{uf.name}** ({tp} стр.)")
            p_input = st.text_input(
                f"Листы для {uf.name} (оставьте пустым для всех, или напр. 6-10, 21-26):",
                value=f"21-{tp}" if tp >= 21 else f"1-{tp}",
                key=f"pg_{uf.name}"
            )
            sel = parse_pages(p_input, tp) if p_input.strip() else list(range(tp))
            for idx in sel:
                pix = doc[idx].get_pixmap(dpi=170)
                image_tasks.append((f"{uf.name} (стр. {idx + 1})", base64.b64encode(pix.tobytes("png")).decode("utf-8")))
        elif ext in ["png", "jpg", "jpeg", "webp"]:
            image_tasks.append((uf.name, base64.b64encode(f_bytes).decode("utf-8")))
        elif ext in ["xlsx", "xls"]:
            text_tasks.append((uf.name, read_excel_text(f_bytes, uf.name)))
        elif ext == "csv":
            text_tasks.append((uf.name, f"=== CSV: {uf.name} ===\n" + f_bytes.decode("utf-8", errors="ignore")))
        elif ext == "docx":
            text_tasks.append((uf.name, read_docx_text(f_bytes, uf.name)))

total_tasks = len(image_tasks) + len(text_tasks)
if total_tasks > 0:
    st.success(f"Готово к обработке фрагментов/файлов: **{total_tasks}**")

    if st.button("🚀 Сформировать спецификацию по ГОСТ", type="primary"):
        if not api_key:
            st.error("Введите API-ключ VseGPT в левой панели!")
            st.stop()

        url = "https://" + "api.vsegpt.ru" + "/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"}

        p1 = (
            "Ты ведущий инженер-проектировщик ЭОМ. Извлеки все позиции оборудования, кабелей и материалов по ГОСТ 21.110. "
            f"РЕЖИМ: {mode}. Если в ячейке дано только текстовое описание без артикула, извлеки все технические характеристики (номинал, полюса, кА, кривая, сечение, IP). "
            "В таблицах объединяй марку кабеля с сечением и учитывай +10% в количестве. На однолинейных схемах собирай аппараты, кабели и обвязку щитов (корпус с запасом 20%, шины N/PE, клеммы, сальники, DIN-рейки). "
            + ("Добавь +10% запаса на кабели. " if add_res else "")
            + 'Верни СТРОГО JSON: {"items": [{"cat": "modular/cable_sys/wiring/lights/cable", "sec": "Раздел", "name": "Наименование и характеристики", "type": "Тип/серия в проекте", "code": "Артикул в проекте (если есть)", "brand": "Бренд в проекте", "unit": "Ед.", "qty": 1.0, "note": "Прим."}]}'
        )

        raw_items = []
        bar = st.progress(0)
        stat = st.empty()
        step = 0

        # Обработка изображений и страниц PDF пачками по 2
        for i in range(0, len(image_tasks), 2):
            batch = image_tasks[i:i + 2]
            labels = [x[0] for x in batch]
            stat.text(f"Этап 1/2: Чтение {', '.join(labels)}...")
            content = [{"type": "text", "text": f"Извлеки позиции из: {', '.join(labels)}."}] + [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{x[1]}", "detail": "high"}} for x in batch
            ]
            try:
                items = call_llm(url, headers, model_choice, [{"role": "system", "content": p1}, {"role": "user", "content": content}]).get("items") or []
                for it in items:
                    it["pg"] = ", ".join(labels)
                raw_items.extend(items)
            except Exception as e:
                st.warning(f"Сбой на {', '.join(labels)}: {e}")
            step += len(batch)
            bar.progress(min(step / total_tasks, 1.0))

        # Обработка Excel, CSV, Word
        for lbl, txt_data in text_tasks:
            stat.text(f"Этап 1/2: Чтение таблицы {lbl}...")
            try:
                items = call_llm(url, headers, model_choice, [
                    {"role": "system", "content": p1},
                    {"role": "user", "content": f"Извлеки позиции из документа:\n{txt_data[:25000]}"}
                ]).get("items") or []
                for it in items:
                    it["pg"] = lbl
                raw_items.extend(items)
            except Exception as e:
                st.warning(f"Сбой на {lbl}: {e}")
            step += 1
            bar.progress(min(step / total_tasks, 1.0))

        if not raw_items:
            st.warning("Позиции не найдены.")
            st.stop()

        need_rep = any(b != "Как в проекте" for b in [b_mod, b_cab, b_wir, b_lgt])
        final_rows = []

        if not need_rep:
            for it in raw_items:
                final_rows.append([it.get("sec"), it.get("name"), it.get("type"), it.get("code"), it.get("brand"), f"{it.get('brand','')} {it.get('code','')}".strip(), it.get("unit"), it.get("qty"), it.get("note"), it.get("pg")])
        else:
            stat.text("Этап 2/2: Подбор актуальных серий и аналогов без выдуманных кодов...")
            p2 = (
                f"Ты ведущий инженер-комплектатор ЭОМ. Переподбери позиции под целевые бренды: modular->{b_mod}, cable_sys->{b_cab}, wiring->{b_wir}, lights->{b_lgt}, cable->оставить по ГОСТ (не менять бренд!). "
                "СТРОГИЕ ПРАВИЛА ПРОТИВ ВЫДУМЫВАНИЯ АРТИКУЛОВ:\n"
                "1. НИКОГДА не выдумывай артикулы транслитерацией и не используй устаревшие коды EKF (mcb4763-..., elcb-...).\n"
