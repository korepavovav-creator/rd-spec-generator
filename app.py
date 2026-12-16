import io, re, json, base64, zipfile, requests, fitz, docx
import pandas as pd
import streamlit as st
from PIL import Image
from streamlit_paste_button import paste_image_button

st.set_page_config(page_title="Генератор спецификаций РД", page_icon="⚡", layout="wide")
st.title("⚡ ИИ-Генератор спецификаций из РД по ГОСТ 21.110")

with st.sidebar:
    st.header("⚙️ Настройки")
    default_key = st.secrets.get("VSEGPT_API_KEY", "") if "VSEGPT_API_KEY" in st.secrets else ""
    api_key = st.text_input("API-ключ VseGPT", value=default_key, type="password")
    st.subheader("1. Производители")
    b_mod = st.selectbox("Автоматика и щиты:", ["Как в проекте", "EKF", "IEK", "Chint", "TDM Electric", "КЭАЗ", "DEKraft"])
    b_cab = st.selectbox("Кабеленесущие системы:", ["Как в проекте", "EKF", "IEK", "ДКС (DKC)", "Промрукав", "Остек"])
    b_wir = st.selectbox("Электроустановочные изделия:", ["Как в проекте", "EKF", "IEK", "Systeme Electric", "Legrand"])
    b_lgt = st.selectbox("Светотехника:", ["Как в проекте", "IEK", "EKF", "Световые Технологии", "Varton", "Jazzway"])
    st.subheader("2. Режим работы")
    mode = st.radio("Режим:", ["Авто (таблицы + схемы)", "Только таблицы спецификаций", "Однолинейные схемы + обвязка ПУЭ/СП"])
    add_res = st.checkbox("Добавить +10% запаса на кабель", value=False)
    model_choice = st.selectbox("Модель ИИ:", ["openai/gpt-4o", "google/gemini-2.5-pro", "openai/gpt-4o-mini"], index=0)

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

def to_png_b64(raw_bytes):
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8"), img

def call_llm(url, headers, model, messages):
    payload = {"model": model, "messages": messages, "temperature": 0.1, "response_format": {"type": "json_object"}}
    r = requests.post(url, headers=headers, json=payload, timeout=150)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:250]}")
    raw = r.json()["choices"][0]["message"]["content"]
    m = re.search(r'\{.*\}', raw, re.DOTALL)
    if not m:
        raise ValueError(f"Ответ ИИ без JSON: {raw[:200]}")
    return json.loads(m.group(0))

c_up, c_paste = st.columns([2, 1])
with c_up:
    uploaded_files = st.file_uploader("Перетащите любые файлы (PDF, фото, Excel, Word)", type=["pdf", "png", "jpg", "jpeg", "webp", "xlsx", "xls", "csv", "docx"], accept_multiple_files=True)
with c_paste:
    st.write("Вставка скриншота:")
    paste_res = paste_image_button(label="📋 Вставить из буфера (Ctrl+V)", background_color="#FF4B4B", text_color="#FFFFFF", errors="ignore")

image_tasks, text_tasks = [], []
if paste_res and paste_res.image_data is not None:
    buf = io.BytesIO()
    paste_res.image_data.save(buf, format="PNG")
    image_tasks.append(("Скриншот из буфера", base64.b64encode(buf.getvalue()).decode("utf-8")))
    st.image(paste_res.image_data, caption="Скриншот из буфера готов", width=350)

if uploaded_files:
    for uf in uploaded_files:
        ext = uf.name.split(".")[-1].lower()
        fb = uf.read()
        if ext == "pdf":
            doc = fitz.open(stream=fb, filetype="pdf")
            tp = len(doc)
            p_in = st.text_input(f"Листы для {uf.name} (пусто = все):", value=f"21-{tp}" if tp >= 21 else f"1-{tp}", key=f"pg_{uf.name}")
            sel = parse_pages(p_in, tp) if p_in.strip() else list(range(tp))
            for idx in sel:
                image_tasks.append((f"{uf.name} (стр.{idx+1})", base64.b64encode(doc[idx].get_pixmap(dpi=180).tobytes("png")).decode("utf-8")))
        elif ext in ["png", "jpg", "jpeg", "webp"]:
            b64, _ = to_png_b64(fb)
            image_tasks.append((uf.name, b64))
        elif ext in ["xlsx", "xls"]:
            xls = pd.ExcelFile(io.BytesIO(fb))
            txt = "\n".join(xls.parse(s).dropna(how="all").to_csv(index=False) for s in xls.sheet_names)
            if txt.strip():
                text_tasks.append((uf.name, txt))
        elif ext == "csv":
            text_tasks.append((uf.name, fb.decode("utf-8", errors="ignore")))
        elif ext == "docx":
            d = docx.Document(io.BytesIO(fb))
            txt = "\n".join([p.text for p in d.paragraphs if p.text.strip()] + [" | ".join(c.text.strip() for c in r.cells) for t in d.tables for r in t.rows])
            if txt.strip():
                text_tasks.append((uf.name, txt))
            with zipfile.ZipFile(io.BytesIO(fb)) as z:
                media = [f for f in z.namelist() if f.startswith("word/media/")]
                for idx_m, m_file in enumerate(media, 1):
                    try:
                        b64, pil_img = to_png_b64(z.read(m_file))
                        image_tasks.append((f"{uf.name} (схема {idx_m})", b64))
                        st.image(pil_img, caption=f"Найдена схема в {uf.name} (рис.{idx_m})", width=400)
                    except Exception:
                        pass

total_tasks = len(image_tasks) + len(text_tasks)
if total_tasks > 0 and st.button("🚀 Сформировать спецификацию по ГОСТ", type="primary"):
    if not api_key:
        st.error("Введите API-ключ VseGPT!")
        st.stop()
    url = "https://" + "api.vsegpt.ru" + "/v1/chat/completions"
    headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"}
    p1 = (
        "Ты ведущий инженер-проектировщик ЭОМ. Составь полную спецификацию по ГОСТ 21.110, ПУЭ и СП 256.1325800. "
        f"РЕЖИМ: {mode}. "
        "ЕСЛИ НА ИЗОБРАЖЕНИИ ОДНОЛИНЕЙНАЯ СХЕМА (ВРУ, ЩР, ЩО, ЩАО и др.): "
        "1) Внимательно прочитай каждый аппарат на вводе и на каждой отходящей группе (QF, QS, QFD, KM, УЗО, АВДТ, ОПС, счетчик, трансформаторы тока) — укажи тип, полюса (1P, 3P, 1P+N, 3P+N), номинальный ток (А), характеристику (B, C, D), отключающую способность (6кА/10кА), ток утечки (30мА/100мА/300мА). "
        "2) Считай марку, сечение и длину (L, м) каждого отходящего и питающего кабеля со схемы и просуммируй одинаковые сечения. "
        "3) По правилам ПУЭ и СП 256 ОБЯЗАТЕЛЬНО рассчитай суммарное число модулей всех аппаратов в щите и добавь в спецификацию: корпус щита (навесной/встраиваемый/напольный, IP31/IP54) с запасом 20-30% свободных мест, нулевую шину N на изоляторе, шину заземления PE, клеммные зажимы (если есть), сальники PG/MG под количество кабелей, ограничители на DIN-рейку и маркировку. "
        "ЕСЛИ НА ИЗОБРАЖЕНИИ ТАБЛИЦА: извлеки все строки, объединяя марку кабеля с сечением и учитывая +10%. "
        + ("Добавь +10% запаса на все кабели. " if add_res else "")
        + 'Верни СТРОГО JSON: {"items": [{"cat": "modular/cable_sys/wiring/lights/cable", "sec": "Имя щита или раздела", "name": "Наименование по ГОСТ", "type": "Тип, серия, характеристики", "code": "Артикул (если есть)", "brand": "Бренд", "unit": "шт/м", "qty": 1.0, "note": "Группа со схемы или расчёт по ПУЭ"}]}'
    )

    raw_items, bar, stat, step = [], st.progress(0), st.empty(), 0
    for i in range(0, len(image_tasks), 2):
        batch = image_tasks[i:i+2]
        lbls = [x[0] for x in batch]
        stat.text(f"Этап 1/2: Инженерный разбор {', '.join(lbls)}...")
        content = [{"type": "text", "text": f"Выполни полный инженерный разбор по ГОСТ 21.110 и ПУЭ для: {', '.join(lbls)}."}] + [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{x[1]}", "detail": "high"}} for x in batch]
        try:
            items = call_llm(url, headers, model_choice, [{"role": "system", "content": p1}, {"role": "user", "content": content}]).get("items") or []
            for it in items: it["pg"] = ", ".join(lbls)
            raw_items.extend(items)
        except Exception as e:
            st.warning(f"Сбой на {', '.join(lbls)}: {e}")
        step += len(batch)
        bar.progress(min(step / total_tasks, 1.0))

    for lbl, txt_data in text_tasks:
        stat.text(f"Этап 1/2: Чтение текста {lbl}...")
        try:
            items = call_llm(url, headers, model_choice, [{"role": "system", "content": p1}, {"role": "user", "content": f"Документ {lbl}:\n{txt_data[:25000]}"}]).get("items") or []
            for it in items: it["pg"] = lbl
            raw_items.extend(items)
        except Exception as e:
            st.warning(f"Сбой на {lbl}: {e}")
        step += 1
        bar.progress(min(step / total_tasks, 1.0))

    if not raw_items:
        st.warning("Не удалось распознать позиции.")
        st.stop()

    need_rep = any(b != "Как в проекте" for b in [b_mod, b_cab, b_wir, b_lgt])
    final_rows = []
    if not need_rep:
        for it in raw_items:
            final_rows.append([it.get("sec"), it.get("name"), it.get("type"), it.get("code"), it.get("brand"), f"{it.get('brand','')} {it.get('code','')}".strip(), it.get("unit"), it.get("qty"), it.get("note"), it.get("pg")])
    else:
        stat.text("Этап 2/2: Подбор актуальных серий без выдуманных кодов...")
