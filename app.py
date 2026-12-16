import io, re, json, base64, zipfile, requests, fitz, docx
import pandas as pd
import streamlit as st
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
    payload = {"model": model, "messages": messages, "temperature": 0.1, "response_format": {"type": "json_object"}}
    r = requests.post(url, headers=headers, json=payload, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    raw = r.json()["choices"][0]["message"]["content"]
    m = re.search(r'\{.*\}', raw, re.DOTALL)
    if not m:
        raise ValueError(f"Модель вернула текст без JSON: {raw[:150]}")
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
    image_tasks.append(("Скриншот из буфера", base64.b64encode(buf.getvalue()).decode("utf-8"), "png"))
    st.image(paste_res.image_data, caption="Скриншот готов", width=320)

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
                image_tasks.append((f"{uf.name} (стр.{idx+1})", base64.b64encode(doc[idx].get_pixmap(dpi=170).tobytes("png")).decode("utf-8"), "png"))
        elif ext in ["png", "jpg", "jpeg", "webp"]:
            mime_ext = "jpeg" if ext == "jpg" else ext
            image_tasks.append((uf.name, base64.b64encode(fb).decode("utf-8"), mime_ext))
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
            # Достаём все встроенные в Word картинки/скриншоты
            with zipfile.ZipFile(io.BytesIO(fb)) as z:
                media = [f for f in z.namelist() if f.startswith("word/media/") and f.split(".")[-1].lower() in ["png", "jpg", "jpeg", "webp"]]
                for idx_m, m_file in enumerate(media, 1):
                    m_ext = m_file.split(".")[-1].lower()
                    m_ext = "jpeg" if m_ext == "jpg" else m_ext
                    image_tasks.append((f"{uf.name} (рис.{idx_m})", base64.b64encode(z.read(m_file)).decode("utf-8"), m_ext))

total_tasks = len(image_tasks) + len(text_tasks)
if total_tasks > 0 and st.button("🚀 Сформировать спецификацию по ГОСТ", type="primary"):
    if not api_key:
        st.error("Введите API-ключ VseGPT!")
        st.stop()
    url = "https://" + "api.vsegpt.ru" + "/v1/chat/completions"
    headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"}
    p1 = f"Ты инженер ЭОМ. Извлеки позиции по ГОСТ 21.110. Режим: {mode}. В таблицах объединяй марку кабеля с сечением и +10%. На схемах собирай аппараты, кабели и обвязку щитов (корпус +20%, шины, клеммы, сальники, DIN-рейки). " + ("Добавь +10% на кабели. " if add_res else "") + 'Верни JSON: {"items": [{"cat": "modular/cable_sys/wiring/lights/cable", "sec": "Раздел", "name": "Наименование", "type": "Тип/серия", "code": "Артикул", "brand": "Бренд", "unit": "Ед.", "qty": 1.0, "note": "Прим."}]}'
    raw_items, bar, stat, step = [], st.progress(0), st.empty(), 0

    for i in range(0, len(image_tasks), 2):
        batch = image_tasks[i:i+2]
        lbls = [x[0] for x in batch]
        stat.text(f"Этап 1/2: Чтение {', '.join(lbls)}...")
        content = [{"type": "text", "text": f"Извлеки позиции из: {', '.join(lbls)}."}] + [{"type": "image_url", "image_url": {"url": f"data:image/{x[2]};base64,{x[1]}", "detail": "high"}} for x in batch]
        try:
            items = call_llm(url, headers, model_choice, [{"role": "system", "content": p1}, {"role": "user", "content": content}]).get("items") or []
            for it in items: it["pg"] = ", ".join(lbls)
            raw_items.extend(items)
        except Exception as e:
            st.warning(f"Сбой на {', '.join(lbls)}: {e}")
        step += len(batch)
        bar.progress(min(step / total_tasks, 1.0))

    for lbl, txt_data in text_tasks:
        stat.text(f"Этап 1/2: Чтение {lbl}...")
        try:
            items = call_llm(url, headers, model_choice, [{"role": "system", "content": p1}, {"role": "user", "content": f"Документ {lbl}:\n{txt_data[:25000]}"}]).get("items") or []
            for it in items: it["pg"] = lbl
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
        stat.text("Этап 2/2: Подбор актуальных серий без выдуманных кодов...")
        p2 = f"Ты инженер-комплектатор. Переподбери под бренды: modular->{b_mod}, cable_sys->{b_cab}, wiring->{b_wir}, lights->{b_lgt}, cable->ГОСТ (не менять). ЗАПРЕЩЕНО выдумывать коды и брать старые серии EKF (mcb4763, elcb). Для EKF бери актуальные серии: ВА 47-63N PROxima (M63...), ВА 47-100 PROxima, ВД-100N PROxima (E104...), ВА88, ЩРН/ЩРВ PROxima. Если точный код неизвестен на 100%, пиши в code: 'Подбор по каталогу [Бренд] ([Серия])'. Если бренд не выпускает товар (кабель, пена), ставь 'По ГОСТ / РФ'. " + 'Верни JSON: {"items": [{"idx": 0, "type": "Серия/марка", "code": "Артикул или статус", "brand": "Бренд", "note": "Аналог вместо [исходный арт.]"}]}'
        for c_start in range(0, len(raw_items), 25):
            chunk = raw_items[c_start:c_start+25]
            slim = [{"idx": i, "cat": x.get("cat"), "name": x.get("name"), "type": x.get("type"), "code": x.get("code"), "brand": x.get("brand")} for i, x in enumerate(chunk)]
            try:
                rep_map = {r["idx"]: r for r in (call_llm(url, headers, model_choice, [{"role": "system", "content": p2}, {"role": "user", "content": json.dumps(slim, ensure_ascii=False)}]).get("items") or []) if "idx" in r}
            except Exception as e:
                st.warning(f"Ошибка переподбора: {e}")
                rep_map = {}
            for i, it in enumerate(chunk):
                r = rep_map.get(i, {})
                final_rows.append([it.get("sec"), it.get("name"), r.get("type") or it.get("type"), r.get("code") or it.get("code"), r.get("brand") or it.get("brand"), f"{it.get('brand','')} {it.get('code','')}".strip(), it.get("unit"), it.get("qty"), r.get("note") or it.get("note"), it.get("pg")])

    stat.text("Готово!")
