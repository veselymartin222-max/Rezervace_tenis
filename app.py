import io
import os
import html
import requests
import streamlit as st
import streamlit.components.v1 as components
import psycopg2
from datetime import timedelta, date

# --- NASTAVENÍ STRÁNKY ---
st.set_page_config(page_title="Pronájem kurtů TJ Sokol Hrabová", layout="wide")
st.title("🎾 Pronájem kurtů TJ Sokol Hrabová")

# --- VÝCHOZÍ ČLENOVÉ PŘI PRVNÍM VYTVOŘENÍ TABULKY ---
VYCHOZI_CLENOVE = [
    "Šulák",
    "Janša",
    "Vášová",
    "Huťka",
    "Hořínek",
    "Targoš",
    "Janeček",
    "Nytrová",
    "Horák",
    "Veselý",
    "Heczko",
]

# --- ČASOVÉ BLOKY (posun od 12:30, konec v 21:15) ---
CASOVE_BLOKY = [
    "07:00 - 08:45",
    "08:45 - 10:30",
    "10:30 - 12:15",
    "12:30 - 14:15",
    "14:15 - 16:00",
    "16:00 - 17:45",
    "17:45 - 19:30",
    "19:30 - 21:15",
]
DNY_V_TYDNU = ["Pondělí", "Úterý", "Středa", "Čtvrtek", "Pátek", "Sobota", "Neděle"]
KURTY = [1, 2]
VYCHOZI_CENA = 160

# --- PŘIPOJENÍ K DATABÁZI NEON.TECH ---
def get_secret_value(key):
    val = os.environ.get(key)
    if val:
        return val
    if key in st.secrets:
        return str(st.secrets[key])
    return None

def get_history_pin():
    pin = get_secret_value("HISTORIE_PIN")
    return pin.strip() if pin else "1234"

def je_historicky_datum(cilove_datum):
    return cilove_datum < date.today()

def over_kod_historie(cilove_datum, zadany_kod):
    if not je_historicky_datum(cilove_datum):
        return True, None
    spravny_kod = get_history_pin()
    if (zadany_kod or "").strip() == spravny_kod:
        return True, None
    return False, "Pro uložení nebo mazání v již proběhlém dni zadejte platný 4místný kód (HISTORIE_PIN)."

def get_database_url():
    url = get_secret_value("DATABASE_URL")
    if not url:
        raise RuntimeError("Chybí DATABASE_URL v proměnných prostředí i v st.secrets.")
    return url

def get_connection():
    return psycopg2.connect(get_database_url())

def init_db():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS rezervace (
            id SERIAL PRIMARY KEY,
            kurt INTEGER NOT NULL,
            datum DATE NOT NULL,
            den_v_tydnu INTEGER NOT NULL,
            casovy_blok VARCHAR(50) NOT NULL,
            jmeno VARCHAR(100) NOT NULL,
            cena INTEGER NOT NULL,
            je_pravidelna BOOLEAN DEFAULT FALSE
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS clenove_klubu (
            id SERIAL PRIMARY KEY,
            jmeno VARCHAR(100) UNIQUE NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS spravci_tydne (
            tyden_pondeli DATE PRIMARY KEY,
            spravce_jmeno VARCHAR(100) NOT NULL
        );
    """)
    cur.execute("SELECT COUNT(*) FROM clenove_klubu;")
    pocet_clenu = cur.fetchone()[0]
    if pocet_clenu == 0:
        for jmeno in VYCHOZI_CLENOVE:
            cur.execute("""
                INSERT INTO clenove_klubu (jmeno)
                VALUES (%s)
                ON CONFLICT (jmeno) DO NOTHING;
            """, (jmeno,))
    conn.commit()
    cur.close()
    conn.close()

init_db()

# --- PRÁCE SE ČLENY KLUBU V DATABÁZI ---
def nacti_cleny_klubu():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, jmeno FROM clenove_klubu ORDER BY jmeno ASC;")
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows

def pridej_clena_klubu(jmeno_val):
    ciste_jmeno = " ".join(jmeno_val.strip().split())
    if not ciste_jmeno:
        return False, "Zadejte jméno člena klubu."
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO clenove_klubu (jmeno)
            VALUES (%s)
            ON CONFLICT (jmeno) DO NOTHING;
        """, (ciste_jmeno,))
        inserted = cur.rowcount > 0
        conn.commit()
        if inserted:
            return True, f"Člen „{ciste_jmeno}“ byl přidán."
        return False, f"Člen „{ciste_jmeno}“ už v seznamu je."
    finally:
        cur.close()
        conn.close()

def smaz_clena_klubu(clen_id):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM clenove_klubu WHERE id = %s;", (clen_id,))
    conn.commit()
    cur.close()
    conn.close()

# --- SPRÁVCE NA TÝDEN ---
def nacti_spravce_tydne(pondeli_date):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT spravce_jmeno FROM spravci_tydne WHERE tyden_pondeli = %s;", (pondeli_date,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row[0] if row else None

def uloz_spravce_tydne(pondeli_date, spravce_val):
    conn = get_connection()
    cur = conn.cursor()
    if not spravce_val or spravce_val == "— Bez správce —":
        cur.execute("DELETE FROM spravci_tydne WHERE tyden_pondeli = %s;", (pondeli_date,))
    else:
        cur.execute("""
            INSERT INTO spravci_tydne (tyden_pondeli, spravce_jmeno)
            VALUES (%s, %s)
            ON CONFLICT (tyden_pondeli) DO UPDATE SET spravce_jmeno = EXCLUDED.spravce_jmeno;
        """, (pondeli_date, spravce_val))
    conn.commit()
    cur.close()
    conn.close()

# --- TELEGRAM NOTIFIKACE ---
def posli_zpravu_telegram(text):
    token = get_secret_value("TELEGRAM_BOT_TOKEN")
    chat_id = get_secret_value("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        requests.post(url, json={"chat_id": chat_id, "text": text}, timeout=5)
    except Exception:
        pass

# --- POMOCNÁ FUNKCE PRO ULOŽENÍ REZERVACE ---
def uloz_rezervaci(kurt_val, datum_val, blok_val, jmeno_val, cena_val, pravidelna_val, pin_val=""):
    ok_pin, chyba_pin = over_kod_historie(datum_val, pin_val)
    if not ok_pin:
        return False, chyba_pin

    conn = get_connection()
    cur = conn.cursor()
    den_idx = datum_val.weekday()

    if pravidelna_val:
        cur.execute("""
            DELETE FROM rezervace
            WHERE kurt = %s AND den_v_tydnu = %s AND casovy_blok = %s AND je_pravidelna = TRUE
        """, (kurt_val, den_idx, blok_val))
    else:
        cur.execute("""
            DELETE FROM rezervace
            WHERE kurt = %s AND datum = %s AND casovy_blok = %s AND je_pravidelna = FALSE
        """, (kurt_val, datum_val, blok_val))

    cur.execute("""
        INSERT INTO rezervace (kurt, datum, den_v_tydnu, casovy_blok, jmeno, cena, je_pravidelna)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
    """, (kurt_val, datum_val, den_idx, blok_val, jmeno_val.strip(), cena_val, pravidelna_val))
    conn.commit()
    cur.close()
    conn.close()

    typ_text = "Pravidelná (týdně)" if pravidelna_val else "Jednorázová"
    posli_zpravu_telegram(
        f"🎾 Nová rezervace – TJ Sokol Hrabová\n"
        f"Kurt: č. {kurt_val}\n"
        f"Datum: {datum_val.strftime('%d.%m.%Y')} ({DNY_V_TYDNU[den_idx]})\n"
        f"Čas: {blok_val}\n"
        f"Hráč: {jmeno_val.strip()}\n"
        f"Cena: {cena_val} Kč\n"
        f"Typ: {typ_text}"
    )
    return True, None

# --- NAČTENÍ AKTUÁLNÍCH ČLENŮ KLUBU ---
clenove_zaznamy = nacti_cleny_klubu()
jen_jmena_clenu = [jmeno for _, jmeno in clenove_zaznamy]
moznosti_hrace = ["— Ruční zadání (nečlen / jiný nájemce) —"] + jen_jmena_clenu

# --- STAV PRO POSUN DNŮ ---
if "vybrane_datum" not in st.session_state:
    st.session_state.vybrane_datum = date.today()

vybrane_datum = st.session_state.vybrane_datum
pondeli = vybrane_datum - timedelta(days=vybrane_datum.weekday())
nedele = pondeli + timedelta(days=6)

# --- NAČTENÍ REZERVACÍ A SPRÁVCE PRO TÝDEN ---
def nacti_rezervace_tydne(pondeli_date):
    conn = get_connection()
    cur = conn.cursor()
    nedele_date = pondeli_date + timedelta(days=6)
    cur.execute("""
        SELECT id, kurt, datum, den_v_tydnu, casovy_blok, jmeno, cena, je_pravidelna
        FROM rezervace
        WHERE (je_pravidelna = FALSE AND datum BETWEEN %s AND %s)
           OR (je_pravidelna = TRUE AND datum <= %s)
        ORDER BY datum, casovy_blok
    """, (pondeli_date, nedele_date, nedele_date))
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows

# --- HISTORIE TÝDNŮ: TRŽBY A SPRÁVCI ---
def nacti_historii_tydnu():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, kurt, datum, den_v_tydnu, casovy_blok, jmeno, cena, je_pravidelna
        FROM rezervace
        ORDER BY datum ASC;
    """)
    vsechny_rez = cur.fetchall()

    cur.execute("""
        SELECT tyden_pondeli, spravce_jmeno
        FROM spravci_tydne
        ORDER BY tyden_pondeli DESC;
    """)
    spravci_rows = cur.fetchall()
    cur.close()
    conn.close()

    mapa_spravcu = {pondeli_d: jmeno for pondeli_d, jmeno in spravci_rows}

    dnes_pondeli = date.today() - timedelta(days=date.today().weekday())
    nejstarsi_pondeli = dnes_pondeli

    for r in vsechny_rez:
        r_datum = r[2]
        r_pondeli = r_datum - timedelta(days=r_datum.weekday())
        if r_pondeli < nejstarsi_pondeli:
            nejstarsi_pondeli = r_pondeli

    for p_datum in mapa_spravcu:
        if p_datum < nejstarsi_pondeli:
            nejstarsi_pondeli = p_datum

    prehled = []
    aktualni_p = dnes_pondeli
    while aktualni_p >= nejstarsi_pondeli:
        aktualni_n = aktualni_p + timedelta(days=6)
        mapa_tydne = {}

        for r in vsechny_rez:
            r_id, kurt, r_datum, den_idx, blok, jmeno, cena, pravidelna = r
            if pravidelna:
                den_v_tydnu_datum = aktualni_p + timedelta(days=den_idx)
                if r_datum > den_v_tydnu_datum:
                    continue
            else:
                if not (aktualni_p <= r_datum <= aktualni_n):
                    continue

            klic = (kurt, den_idx, blok)
            if klic not in mapa_tydne or not pravidelna:
                mapa_tydne[klic] = cena

        trzba_tyden = sum(mapa_tydne.values())
        spravce = mapa_spravcu.get(aktualni_p, "—")

        if trzba_tyden > 0 or spravce != "—" or aktualni_p == dnes_pondeli:
            prehled.append({
                "pondeli": aktualni_p,
                "nedele": aktualni_n,
                "obdobi": f"{aktualni_p.strftime('%d.%m.%Y')} – {aktualni_n.strftime('%d.%m.%Y')}",
                "spravce": spravce,
                "trzba": trzba_tyden,
            })

        aktualni_p -= timedelta(days=7)

    return prehled

def vytvor_excel_historie(historie_tydnu):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = Workbook()
    ws = wb.active
    ws.title = "Historie tydnu"

    hlavicka = ["Týden (Po – Ne)", "Služba (správce)", "Vybrané peníze (Kč)"]
    ws.append(hlavicka)

    header_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    header_font = Font(bold=True, color="111827")

    for col_idx in range(1, 4):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    celkem = 0
    for polozka in historie_tydnu:
        trzba_val = int(polozka["trzba"])
        celkem += trzba_val
        ws.append([polozka["obdobi"], polozka["spravce"], trzba_val])

    sum_row_idx = len(historie_tydnu) + 2
    ws.cell(row=sum_row_idx, column=1, value="Celkem")
    ws.cell(row=sum_row_idx, column=2, value="")
    ws.cell(row=sum_row_idx, column=3, value=celkem)

    total_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    total_font = Font(bold=True, color="111827")
    for col_idx in range(1, 4):
        c = ws.cell(row=sum_row_idx, column=col_idx)
        c.fill = total_fill
        c.font = total_font

    for r_idx in range(2, sum_row_idx + 1):
        ws.cell(row=r_idx, column=1).alignment = Alignment(horizontal="center")
        ws.cell(row=r_idx, column=2).alignment = Alignment(horizontal="center")
        c_trzba = ws.cell(row=r_idx, column=3)
        c_trzba.alignment = Alignment(horizontal="right")
        c_trzba.number_format = "#,##0"

    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()

rezervace = nacti_rezervace_tydne(pondeli)
spravce_tydne = nacti_spravce_tydne(pondeli)

# --- HLAVNÍ NADPIS A ŘÁDEK SPRÁVCE NA TÝDEN ---
st.subheader(f"Týdenní rozpis: {pondeli.strftime('%d.%m.%Y')} – {nedele.strftime('%d.%m.%Y')} (vybraný den: {vybrane_datum.strftime('%d.%m.%Y')})")
st.markdown(f"**Správce:** {spravce_tydne if spravce_tydne else '—'}")

# --- RYCHLÁ ZÁLOŽKA PRO ZADÁNÍ REZERVACE DO KONKRÉTNÍHO POLÍČKA ---
with st.expander("📝 Rychlé zadání pronájmu (výběr dne, času a kurtu)", expanded=False):
    r_den_idx = st.selectbox(
        "Den v týdnu",
        options=list(range(7)),
        index=vybrane_datum.weekday(),
        format_func=lambda idx: f"{DNY_V_TYDNU[idx]} ({(pondeli + timedelta(days=idx)).strftime('%d.%m.%Y')})",
        key="rz_den"
    )
    r_cilove_datum = pondeli + timedelta(days=r_den_idx)
    r_pin = ""
    if je_historicky_datum(r_cilove_datum):
        r_pin = st.text_input(
            "4místný kód pro zásah do historie",
            max_chars=4,
            type="password",
            key="rz_pin"
        )

    with st.form("rychle_zadani", clear_on_submit=True):
        c1, c2 = st.columns(2)
        with c1:
            r_blok = st.selectbox("Časový blok", CASOVE_BLOKY)
        with c2:
            r_kurt = st.selectbox("Kurt", KURTY, format_func=lambda x: f"Kurt č. {x}")

        c4, c5, c6 = st.columns(3)
        with c4:
            r_clen = st.selectbox("Člen klubu", moznosti_hrace)
        with c5:
            r_jmeno_rucne = st.text_input("Nebo zadejte jméno ručně")
        with c6:
            r_cena = st.number_input("Částka (Kč)", min_value=0, step=10, value=VYCHOZI_CENA)

        r_pravidelna = st.checkbox("🔁 Pravidelný týdenní pronájem", key="r_prav")
        if st.form_submit_button("Uložit do rozpisu"):
            final_jmeno = r_jmeno_rucne.strip() if r_jmeno_rucne.strip() else (
                "" if r_clen.startswith("—") else r_clen
            )
            if not final_jmeno:
                st.warning("Vyberte člena klubu nebo zadejte jméno ručně.")
            else:
                ok_uloz, chyba_uloz = uloz_rezervaci(
                    r_kurt, r_cilove_datum, r_blok, final_jmeno, r_cena, r_pravidelna, pin_val=r_pin
                )
                if not ok_uloz:
                    st.error(chyba_uloz)
                else:
                    st.success(f"Uloženo: Kurt č. {r_kurt}, {r_cilove_datum.strftime('%d.%m.%Y')} ({r_blok}) – {final_jmeno}.")
                    st.rerun()

# --- POSTRANNÍ PANEL: NOVÁ REZERVACE, SMAZÁNÍ REZERVACE, SPRÁVCE A ČLENOVÉ ---
with st.sidebar:
    st.header("➕ Nová rezervace")
    f_datum = st.date_input("Datum (nebo začátek pravidelného pronájmu)", value=vybrane_datum, key="sb_datum")
    f_pin = ""
    if je_historicky_datum(f_datum):
        f_pin = st.text_input(
            "4místný kód pro zásah do historie",
            max_chars=4,
            type="password",
            key="sb_nova_pin"
        )

    with st.form("nova_rezervace", clear_on_submit=True):
        f_kurt = st.selectbox("Kurt", KURTY, format_func=lambda x: f"Kurt č. {x}")
        f_blok = st.selectbox("Časový blok", CASOVE_BLOKY)
        f_clen = st.selectbox("Člen klubu", moznosti_hrace, key="sb_clen")
        f_jmeno = st.text_input("Nebo jméno hráče / nájemce ručně")
        f_cena = st.number_input("Částka (Kč)", min_value=0, step=10, value=VYCHOZI_CENA)
        f_pravidelna = st.checkbox("🔁 Pravidelný týdenní pronájem")

        if st.form_submit_button("Uložit rezervaci"):
            final_jmeno = f_jmeno.strip() if f_jmeno.strip() else (
                "" if f_clen.startswith("—") else f_clen
            )
            if not final_jmeno:
                st.warning("Vyberte člena klubu nebo vyplňte jméno.")
            else:
                ok_uloz, chyba_uloz = uloz_rezervaci(
                    f_kurt, f_datum, f_blok, final_jmeno, f_cena, f_pravidelna, pin_val=f_pin
                )
                if not ok_uloz:
                    st.error(chyba_uloz)
                else:
                    st.success("Rezervace uložena!")
                    st.rerun()

    st.divider()
    st.header("🗑️ Smazat rezervaci")
    polozky_ke_smazani = []
    for r in rezervace:
        r_id, kurt, r_datum, den_idx, blok, jmeno, cena, pravidelna = r
        aktualni_den_datum = pondeli + timedelta(days=den_idx)
        if pravidelna and r_datum > aktualni_den_datum:
            continue
        typ_popis = "🔁 Pravidelná" if pravidelna else f"📅 {r_datum.strftime('%d.%m.')}"
        nazev_dne = DNY_V_TYDNU[den_idx]
        popis = f"Kurt {kurt} | {nazev_dne} {blok} | {jmeno} ({cena} Kč) [{typ_popis}]"
        polozky_ke_smazani.append((popis, r_id, pravidelna, aktualni_den_datum, kurt, den_idx, blok, jmeno, cena))

    if polozky_ke_smazani:
        vybrana_polozka = st.selectbox(
            "Vyberte rezervaci ke smazání:",
            options=polozky_ke_smazani,
            format_func=lambda x: x[0]
        )
        (
            popis_polozky,
            id_ke_smazani,
            je_pravidelna_mazana,
            datum_polozky,
            kurt_polozky,
            den_idx_polozky,
            blok_polozky,
            jmeno_polozky,
            cena_polozky,
        ) = vybrana_polozka

        je_v_historii = je_historicky_datum(datum_polozky)
        pin_mazani = ""
        if je_v_historii:
            pin_mazani = st.text_input(
                "4místný kód pro zásah do historie",
                max_chars=4,
                type="password",
                key="sb_smaz_pin"
            )

        if st.button("🗑️ Smazat vybranou rezervaci", type="primary"):
            ok_pin, chyba_pin = over_kod_historie(datum_polozky, pin_mazani)
            if not ok_pin:
                st.error(chyba_pin)
            else:
                conn = get_connection()
                cur = conn.cursor()

                if je_pravidelna_mazana and not je_v_historii:
                    posledni_den_historie = datum_polozky - timedelta(days=1)
                    cur.execute("SELECT datum FROM rezervace WHERE id = %s;", (id_ke_smazani,))
                    row_datum = cur.fetchone()
                    puvodni_datum = row_datum[0] if row_datum else datum_polozky

                    if puvodni_datum < datum_polozky:
                        cur.execute("""
                            UPDATE rezervace
                            SET datum = %s, den_v_tydnu = %s
                            WHERE id = %s;
                        """, (posledni_den_historie, posledni_den_historie.weekday(), id_ke_smazani))
                        zprava_po_smazani = "Pravidelná rezervace byla ukončena od vybraného dne dál; starší historie zůstala zachována."
                    else:
                        cur.execute("DELETE FROM rezervace WHERE id = %s;", (id_ke_smazani,))
                        zprava_po_smazani = "Pravidelná rezervace byla odstraněna."
                else:
                    cur.execute("DELETE FROM rezervace WHERE id = %s;", (id_ke_smazani,))
                    zprava_po_smazani = "Rezervace pro vybraný den byla smazána."

                conn.commit()
                cur.close()
                conn.close()

                posli_zpravu_telegram(
                    f"🗑️ Zrušena rezervace – TJ Sokol Hrabová\n"
                    f"Položka: {popis_polozky}"
                )
                st.success(zprava_po_smazani)
                st.rerun()
    else:
        st.caption("V tomto týdnu nejsou žádné rezervace ke smazání.")

    st.divider()
    st.header("🛡️ Správce na týden")
    with st.form("nastav_spravce"):
        st.caption(f"Týden: {pondeli.strftime('%d.%m.%Y')} – {nedele.strftime('%d.%m.%Y')}")
        moznosti_spravce = ["— Bez správce —"] + jen_jmena_clenu
        aktualni_index = moznosti_spravce.index(spravce_tydne) if spravce_tydne in moznosti_spravce else 0
        s_clen = st.selectbox("Správce (jedno jméno na týden)", moznosti_spravce, index=aktualni_index)
        if st.form_submit_button("Uložit správce"):
            uloz_spravce_tydne(pondeli, s_clen)
            st.success("Správce pro tento týden uložen!")
            st.rerun()

    st.divider()
    st.header("👥 Členové klubu")
    with st.form("pridat_clena", clear_on_submit=True):
        nove_jmeno_clena = st.text_input("Přidat člena (jméno a příjmení)")
        if st.form_submit_button("➕ Přidat člena"):
            ok, zprava = pridej_clena_klubu(nove_jmeno_clena)
            if ok:
                st.success(zprava)
                st.rerun()
            else:
                st.warning(zprava)

    if clenove_zaznamy:
        clen_ke_smazani = st.selectbox(
            "Odebrat člena ze seznamu:",
            options=clenove_zaznamy,
            format_func=lambda item: item[1],
            key="sb_smaz_clena"
        )
        if st.button("🗑️ Odebrat člena"):
            smaz_clena_klubu(clen_ke_smazani[0])
            st.success(f"Člen „{clen_ke_smazani[1]}“ byl odebrán.")
            st.rerun()
    else:
        st.caption("V databázi zatím nejsou žádní členové.")

# --- MAPOVÁNÍ REZERVACÍ ---
celkova_trzba_tyden = 0
mapa_rez = {}

for r in rezervace:
    r_id, kurt, r_datum, den_idx, blok, jmeno, cena, pravidelna = r
    aktualni_den_datum = pondeli + timedelta(days=den_idx)
    if pravidelna and r_datum > aktualni_den_datum:
        continue
    klic = (kurt, den_idx, blok)
    if klic not in mapa_rez or not pravidelna:
        mapa_rez[klic] = (jmeno, cena, pravidelna)

def bunka_kurtu(kurt_cislo, den_idx, blok):
    global celkova_trzba_tyden
    klic = (kurt_cislo, den_idx, blok)
    if klic in mapa_rez:
        jmeno, cena, pravidelna = mapa_rez[klic]
        ikona = "🔁 " if pravidelna else ""
        celkova_trzba_tyden += cena
        return f"{ikona}{html.escape(jmeno)}<br><small>({cena} Kč)</small>", True
    return "—", False

# --- VYKRESLENÍ ROZPISU: NAPEVMO KURTY VLEVO (1 / 2) I ČAS VPRAVO ---
scroll_container_id = f"rozpis-scroll-{vybrane_datum.isoformat()}"

html_parts = [
    f"""
    <div id="{scroll_container_id}" style="overflow-x: auto; border: 1px solid #9aa5b4; border-radius: 8px; position: relative;">
    <table style="width: 100%; border-collapse: separate; border-spacing: 0; text-align: center; font-size: 0.9rem; color: #111827; background-color: #ffffff;">
      <thead>
        <tr style="background-color: #eef2f6; color: #111827;">
          <th style="position: sticky; left: 0; z-index: 3; padding: 8px 6px; border-right: 2px solid #8c96a5; border-bottom: 2px solid #8c96a5; text-align: center; min-width: 44px; color: #111827; background-color: #e2e8f0;">Kurt</th>
    """
]

for den_idx, nazev_dne in enumerate(DNY_V_TYDNU):
    aktualni_datum = pondeli + timedelta(days=den_idx)
    je_vybrany = aktualni_datum == vybrane_datum
    zvyrazneni = " 📌" if je_vybrany else ""
    hl_bg = "#dbeafe" if je_vybrany else "#eef2f6"
    col_marker = f' data-vybrany-den="1"' if je_vybrany else ""
    html_parts.append(
        f'<th{col_marker} style="padding: 8px 8px; border-right: 1px solid #cfd6df; border-bottom: 2px solid #8c96a5; '
        f'text-align: center; min-width: 135px; color: #111827; background-color: {hl_bg};">'
        f'{nazev_dne} ({aktualni_datum.strftime("%d.%m.")}){zvyrazneni}</th>'
    )

html_parts.append(
    '<th style="position: sticky; right: 0; z-index: 3; padding: 8px 10px; '
    'border-left: 2px solid #8c96a5; border-bottom: 2px solid #8c96a5; '
    'text-align: center; vertical-align: middle; background-color: #e2e8f0; color: #111827; min-width: 105px;">Čas</th>'
    '</tr></thead><tbody>'
)

for blok in CASOVE_BLOKY:
    radek_k1 = [
        '<tr>',
        '<td style="position: sticky; left: 0; z-index: 2; padding: 6px 6px; border-top: 2px solid #8c96a5; '
        'border-bottom: 1px dashed #b5beca; border-right: 2px solid #8c96a5; background-color: #edf2f7; '
        'color: #111827; font-weight: 700; text-align: center; vertical-align: middle;">1</td>'
    ]
    for den_idx in range(len(DNY_V_TYDNU)):
        k1_obsah, k1_obsazeno = bunka_kurtu(1, den_idx, blok)
        k1_bg = "#dcfce7" if k1_obsazeno else "#ffffff"
        radek_k1.append(
            f'<td style="padding: 6px 8px; border-top: 2px solid #8c96a5; border-bottom: 1px dashed #b5beca; '
            f'border-right: 1px solid #d5dce4; background-color: {k1_bg}; color: #111827; '
            f'text-align: center; vertical-align: middle;">{k1_obsah}</td>'
        )
    radek_k1.append(
        f'<td rowspan="2" style="position: sticky; right: 0; z-index: 2; padding: 7px 10px; '
        f'border-top: 2px solid #8c96a5; border-bottom: 2px solid #8c96a5; border-left: 2px solid #8c96a5; '
        f'background-color: #edf2f7; color: #111827; font-weight: 700; text-align: center; '
        f'vertical-align: middle; white-space: nowrap;">{html.escape(blok)}</td>'
    )
    radek_k1.append('</tr>')
    html_parts.append("".join(radek_k1))

    radek_k2 = [
        '<tr>',
        '<td style="position: sticky; left: 0; z-index: 2; padding: 6px 6px; border-top: 1px dashed #b5beca; '
        'border-bottom: 2px solid #8c96a5; border-right: 2px solid #8c96a5; background-color: #edf2f7; '
        'color: #111827; font-weight: 700; text-align: center; vertical-align: middle;">2</td>'
    ]
    for den_idx in range(len(DNY_V_TYDNU)):
        k2_obsah, k2_obsazeno = bunka_kurtu(2, den_idx, blok)
        k2_bg = "#dcfce7" if k2_obsazeno else "#ffffff"
        radek_k2.append(
            f'<td style="padding: 6px 8px; border-top: 1px dashed #b5beca; border-bottom: 2px solid #8c96a5; '
            f'border-right: 1px solid #d5dce4; background-color: {k2_bg}; color: #111827; '
            f'text-align: center; vertical-align: middle;">{k2_obsah}</td>'
        )
    radek_k2.append('</tr>')
    html_parts.append("".join(radek_k2))

html_parts.append("</tbody></table></div>")
st.markdown("".join(html_parts), unsafe_allow_html=True)

components.html(
    f"""
    <script>
      (function() {{
        const parentDoc = window.parent ? window.parent.document : document;
        function centerSelectedDay() {{
          const box = parentDoc.getElementById("{scroll_container_id}");
          if (!box) return false;
          const target = box.querySelector('[data-vybrany-den="1"]');
          if (!target) return false;
          const boxRect = box.getBoundingClientRect();
          const targetRect = target.getBoundingClientRect();
          const leftStickyWidth = 44;
          const rightStickyWidth = 105;
          const visibleWidth = Math.max(80, box.clientWidth - leftStickyWidth - rightStickyWidth);
          const targetOffset = (targetRect.left - boxRect.left) + box.scrollLeft - leftStickyWidth;
          const centeredScroll = targetOffset - (visibleWidth / 2) + (target.clientWidth / 2);
          box.scrollLeft = Math.max(0, centeredScroll);
          return true;
        }}
        if (!centerSelectedDay()) {{
          setTimeout(centerSelectedDay, 150);
          setTimeout(centerSelectedDay, 450);
        }}
      }})();
    </script>
    """,
    height=0,
)

# --- TÝDENNÍ FINANČNÍ SOUHRN ---
st.divider()
st.metric(label="💰 Celková tržba za vybraný týden (oba kurty dohromady)", value=f"{celkova_trzba_tyden:,} Kč".replace(",", " "))

# --- OVLÁDÁNÍ POSUNU DNŮ / TÝDNŮ POD CELKOVÝM SOUČTEM ---
col_nav1, col_nav2, col_nav3, col_nav4, col_nav5 = st.columns([1.2, 1.2, 1, 1.2, 1.2])
with col_nav1:
    if st.button("◀ Předchozí den", use_container_width=True):
        st.session_state.vybrane_datum -= timedelta(days=1)
        st.rerun()
with col_nav2:
    if st.button("Další den ▶", use_container_width=True):
        st.session_state.vybrane_datum += timedelta(days=1)
        st.rerun()
with col_nav3:
    if st.button("Dnes", use_container_width=True):
        st.session_state.vybrane_datum = date.today()
        st.rerun()
with col_nav4:
    if st.button("◀ Týden", use_container_width=True):
        st.session_state.vybrane_datum -= timedelta(days=7)
        st.rerun()
with col_nav5:
    if st.button("Týden ▶", use_container_width=True):
        st.session_state.vybrane_datum += timedelta(days=7)
        st.rerun()

# --- HISTORIE TRŽEB A SLUŽEB (SPRÁVCŮ) PO TÝDNECH + EXPORT DO EXCELU ---
st.divider()
with st.expander("📊 Historie týdnů: vybrané peníze a služba (správce)", expanded=False):
    historie_tydnu = nacti_historii_tydnu()
    if historie_tydnu:
        celkem_historie = sum(item["trzba"] for item in historie_tydnu)
        st.caption(f"Celkový součet za zobrazené týdny: **{celkem_historie:,} Kč**".replace(",", " "))

        try:
            excel_bytes = vytvor_excel_historie(historie_tydnu)
            st.download_button(
                label="📥 Stáhnout historii do Excelu (.xlsx)",
                data=excel_bytes,
                file_name=f"historie_kurty_hrabova_{date.today().isoformat()}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        except ModuleNotFoundError:
            csv_lines = ["Týden (Po – Ne);Služba (správce);Vybrané peníze (Kč)"]
            for item in historie_tydnu:
                csv_lines.append(f"{item['obdobi']};{item['spravce']};{item['trzba']}")
            csv_lines.append(f"Celkem;;{celkem_historie}")
            st.download_button(
                label="📥 Stáhnout historii jako CSV (doplňte openpyxl pro .xlsx)",
                data="\n".join(csv_lines).encode("utf-8-sig"),
                file_name=f"historie_kurty_hrabova_{date.today().isoformat()}.csv",
                mime="text/csv",
            )

        radky_html = [
            """
            <div style="overflow-x: auto; border: 1px solid #9aa5b4; border-radius: 8px; margin-top: 10px; margin-bottom: 10px;">
            <table style="width: 100%; border-collapse: collapse; text-align: center; font-size: 0.9rem; color: #111827; background-color: #ffffff;">
              <thead>
                <tr style="background-color: #e2e8f0; color: #111827;">
                  <th style="padding: 8px; border-bottom: 2px solid #8c96a5; border-right: 1px solid #cfd6df;">Týden (Po – Ne)</th>
                  <th style="padding: 8px; border-bottom: 2px solid #8c96a5; border-right: 1px solid #cfd6df;">Služba (správce)</th>
                  <th style="padding: 8px; border-bottom: 2px solid #8c96a5;">Vybrané peníze</th>
                </tr>
              </thead>
              <tbody>
            """
        ]

        for idx, polozka in enumerate(historie_tydnu):
            bg_row = "#f8fafc" if idx % 2 == 1 else "#ffffff"
            trzba_fmt = f"{polozka['trzba']:,} Kč".replace(",", " ")
            radky_html.append(
                f'<tr style="background-color: {bg_row}; color: #111827;">'
                f'<td style="padding: 7px 8px; border-bottom: 1px solid #d5dce4; border-right: 1px solid #d5dce4;">{polozka["obdobi"]}</td>'
                f'<td style="padding: 7px 8px; border-bottom: 1px solid #d5dce4; border-right: 1px solid #d5dce4; font-weight: 600;">{html.escape(polozka["spravce"])}</td>'
                f'<td style="padding: 7px 8px; border-bottom: 1px solid #d5dce4; font-weight: 700;">{trzba_fmt}</td>'
                f'</tr>'
            )

        radky_html.append("</tbody></table></div>")
        st.markdown("".join(radky_html), unsafe_allow_html=True)

        vybrany_tyden_hist = st.selectbox(
            "Otevřít konkrétní týden v rozpisu:",
            options=historie_tydnu,
            format_func=lambda x: f"{x['obdobi']} | Správce: {x['spravce']} | {x['trzba']} Kč",
            key="hist_vyber_tydne"
        )
        if st.button("📅 Zobrazit vybraný týden v rozpisu", key="hist_skocit_btn"):
            st.session_state.vybrane_datum = vybrany_tyden_hist["pondeli"]
            st.rerun()
    else:
        st.caption("Zatím nejsou v databázi žádné historické záznamy.")