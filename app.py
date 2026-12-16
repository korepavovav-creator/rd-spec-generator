import io
import re
import json
import base64
import requests
import fitz
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Генератор спецификаций РД", page_icon="⚡", layout="wide")
st.title("⚡ ИИ-Генератор спецификаций из РД по ГОСТ 21.110")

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

def pdf_to_b64(pdf_bytes, indices):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    return [(i + 1, base64.b64encode(doc[i].get_pixmap(dpi=170).tobytes("png")).decode("utf-8")) for i in indices if 0 <= i < len(doc)]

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
        if not api_key or not selected:
            st.error("Проверьте API-ключ и номера страниц!")
            st.stop()

        url = "https://" + "api.vsegpt.ru" + "/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"}

        p1 = (
            "Ты инженер ЭОМ. Извлеки позиции из РД по ГОСТ 21.110. Режим: " + mode + ". "
            "В таблицах объединяй марку кабеля с сечением и учитывай +10%. На схемах собирай аппараты, кабели и обвязку щитов (корпус +20%, шины, клеммы, сальники, DIN-рейки). "
            + ("Добавь +10% запаса на кабели. " if add_res else "")
            + 'Верни JSON: {"items": [{"cat": "modular/cable_sys/wiring/lights/cable", "sec": "Раздел", "name": "Наименование", "type": "Тип/марка", "code": "Артикул", "brand": "Бренд", "unit": "Ед.", "qty": 1.0, "note": "Прим."}]}'
        )

        raw_items = []
        bar = st.progress(0)
        stat = st.empty()
        batches = [selected[i:i + 2] for i in range(0, len(selected), 2)]

        for idx, batch in enumerate(batches):
            stat.text(f"Этап 1/2: Чтение листов {[p + 1 for p in batch]}...")
            imgs = pdf_to_b64(pdf_bytes, batch)
            content = [{"type": "text", "text": f"Извлеки позиции с листов {[p for p, _ in imgs]}."}] + [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b}", "detail": "high"}} for _, b in imgs]
            try:
                items = call_llm(url, headers, model_choice, [{"role": "system", "content": p1}, {"role": "user", "content": content}]).get("items") or []
                for it in items:
                    it["pg"] = ", ".join(str(p) for p, _ in imgs)
                raw_items.extend(items)
            except Exception as e:
                st.warning(f"Сбой на листах {[p + 1 for p in batch]}: {e}")
            bar.progress((idx + 1) / len(batches))

        if not raw_items:
            st.warning("Позиции не найдены.")
            st.stop()

        need_rep = any(b != "Как в проекте" for b in [b_mod, b_cab, b_wir, b_lgt])
        final_rows = []

        if not need_rep:
            for it in raw_items:
                final_rows.append([it.get("sec"), it.get("name"), it.get("type"), it.get("code"), it.get("brand"), f"{it.get('brand','')} {it.get('code','')}".strip(), it.get("unit"), it.get("qty"), it.get("note"), it.get("pg")])
        else:
            stat.text("Этап 2/2: Переподбор артикулов под выбранных производителей...")
            p2 = (
                f"Ты инженер-комплектатор. Переподбери позиции под бренды: modular->{b_mod}, cable_sys->{b_cab}, wiring->{b_wir}, lights->{b_lgt}, cable->ГОСТ. "
                "Если бренд категории не 'Как в проекте', ЗАПРЕЩЕНО оставлять старый артикул (IEK MVA/MDV/YKM и др.)! Укажи реальную серию и артикул нового бренда (для EKF: PROxima/AVERES, mcb4763-..., elcb-..., avdt-..., ЩРН/ЩРВ). "
                'Верни JSON: {"items": [{"idx": 0, "type": "Новая серия", "code": "Новый артикул", "brand": "Новый бренд", "note": "Аналог вместо [старый арт.]"}]}'
            )
            for c_start in range(0, len(raw_items), 25):
                chunk = raw_items[c_start:c_start + 25]
                slim = [{"idx": i, "cat": x.get("cat"), "name": x.get("name"), "type": x.get("type"), "code": x.get("code"), "brand": x.get("brand")} for i, x in enumerate(chunk)]
                try:
                    rep_map = {r["idx"]: r for r in (call_llm(url, headers, model_choice, [{"role": "system", "content": p2}, {"role": "user", "content": json.dumps(slim, ensure_ascii=False)}]).get("items") or []) if "idx" in r}
                except Exception as e:
                    st.warning(f"Ошибка переподбора: {e}")
                    rep_map = {}
                for i, it in enumerate(chunk):
                    r = rep_map.get(i, {})
                    nc = r.get("code") or it.get("code", "")
                    nb = r.get("brand") or it.get("brand", "")
                    if nc and nc == it.get("code") and nb != it.get("brand"):
                        nc = f"Подбор {nb} (требует проверки)"
                    final_rows.append([it.get("sec"), it.get("name"), r.get("type") or it.get("type"), nc, nb, f"{it.get('brand','')} {it.get('code','')}".strip(), it.get("unit"), it.get("qty"), r.get("note") or it.get("note"), it.get("pg")])

        stat.text("Готово!")
        cols = ["Раздел", "Наименование", "Тип, марка", "Новый артикул", "Производитель", "Исходно в проекте", "Ед. изм.", "Кол-во", "Примечание", "Лист"]
        df = pd.DataFrame(final_rows, columns=cols)
        df.insert(0, "Позиция", range(1, len(df) + 1))
        st.success(f"Готово! Сформировано позиций: {len(df)}")
        st.dataframe(df, use_container_width=True)
        out = io.BytesIO()
        with pd.ExcelWriter(out, engine="openpyxl") as w:
            df.to_excel(w, index=False, sheet_name="Спецификация")
        st.download_button("📥 Скачать Excel (.xlsx)", data=out.getvalue(), file_name=f"Спека_{uploaded.name}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
