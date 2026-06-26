import sqlite3
import datetime
import threading
import time
import csv
import os
import sys
import subprocess
import math
import flet as ft

# =========================================================
# OPTIONAL PDF SUPPORT
# =========================================================
PDF_AVAILABLE = True
try:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib import colors as rl_colors
    from reportlab.lib.styles import getSampleStyleSheet
except Exception:
    PDF_AVAILABLE = False

# =========================================================
# OPTIONAL GRAPH SUPPORT
# =========================================================
GRAPH_AVAILABLE = True
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except Exception:
    GRAPH_AVAILABLE = False

DB_NAME = "copperflow_v8.db"
REPORTS_DIR = "copperflow_reports"
GRAPHS_DIR = os.path.join(REPORTS_DIR, "graphs")

# =========================================================
# FILE / OS HELPERS
# =========================================================
def ensure_dirs():
    os.makedirs(REPORTS_DIR, exist_ok=True)
    os.makedirs(GRAPHS_DIR, exist_ok=True)


def abs_report_path(filename):
    ensure_dirs()
    return os.path.abspath(os.path.join(REPORTS_DIR, filename))


def abs_graph_path(filename):
    ensure_dirs()
    return os.path.abspath(os.path.join(GRAPHS_DIR, filename))


def open_file(filepath):
    """Ouvre un fichier avec l'application par défaut du système."""
    try:
        path = os.path.abspath(filepath)
        if sys.platform.startswith("win"):
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True, path
    except Exception as ex:
        return False, str(ex)


# =========================================================
# DATABASE
# =========================================================
def get_conn():
    return sqlite3.connect(DB_NAME, check_same_thread=False)


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock (
            lot TEXT PRIMARY KEY,
            qte_humide REAL DEFAULT 0,
            humidite REAL DEFAULT 0,
            qte_seche REAL DEFAULT 0,
            teneur_cu REAL DEFAULT 0,
            cuivre_contenu REAL DEFAULT 0,
            date TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            type TEXT,
            lot TEXT,
            qte_humide REAL DEFAULT 0,
            humidite REAL DEFAULT 0,
            qte_seche REAL DEFAULT 0,
            teneur_cu REAL DEFAULT 0,
            cuivre_contenu REAL DEFAULT 0,
            tonnage_traite REAL DEFAULT 0,
            recovery REAL DEFAULT 0,
            cathodes REAL DEFAULT 0,
            acide REAL DEFAULT 0,
            revenus REAL DEFAULT 0,
            cout REAL DEFAULT 0,
            profit REAL DEFAULT 0
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS params (
            key TEXT PRIMARY KEY,
            value REAL
        )
    """)

    defaults = [
        ("price_cu", 9000),
        ("recovery_default", 85),
        ("cost_ton", 5),
        ("cost_acid", 1.2),
    ]
    for k, v in defaults:
        cur.execute("INSERT OR IGNORE INTO params(key, value) VALUES(?, ?)", (k, v))

    conn.commit()
    conn.close()


# =========================================================
# GENERIC DB HELPERS
# =========================================================
def fetch_one(query, params=()):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(query, params)
    row = cur.fetchone()
    conn.close()
    return row


def fetch_all(query, params=()):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(query, params)
    rows = cur.fetchall()
    conn.close()
    return rows


def get_param(key, default=0):
    row = fetch_one("SELECT value FROM params WHERE key=?", (key,))
    return row[0] if row else default


def set_param(key, value):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO params(key, value) VALUES(?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value
    """, (key, value))
    conn.commit()
    conn.close()


# =========================================================
# VALIDATION METIER
# =========================================================
class ValidationError(Exception):
    pass


def require_non_empty(value, field_name):
    if value is None or str(value).strip() == "":
        raise ValidationError(f"{field_name} est vide.")
    return str(value).strip()


def require_positive(value, field_name):
    try:
        x = float(value)
    except Exception:
        raise ValidationError(f"{field_name} invalide.")
    if x <= 0:
        raise ValidationError(f"{field_name} doit être > 0.")
    return x


def require_non_negative(value, field_name):
    try:
        x = float(value)
    except Exception:
        raise ValidationError(f"{field_name} invalide.")
    if x < 0:
        raise ValidationError(f"{field_name} ne peut pas être négatif.")
    return x


def require_percent_0_100(value, field_name):
    try:
        x = float(value)
    except Exception:
        raise ValidationError(f"{field_name} invalide.")
    if x < 0 or x > 100:
        raise ValidationError(f"{field_name} doit être compris entre 0 et 100 %.")
    return x


# =========================================================
# INDUSTRIAL CALCULATIONS
# =========================================================
def calc_dry_tonnage(qte_humide, humidite):
    return qte_humide * (1 - humidite / 100.0)


def calc_contained_cu(qte_seche, teneur_cu):
    return qte_seche * (teneur_cu / 100.0)


# =========================================================
# STOCK / KPI ACCESS
# =========================================================
def get_stock_rows():
    return fetch_all("""
        SELECT lot, qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu, date
        FROM stock
        ORDER BY date DESC
    """)


def stock_total_sec():
    row = fetch_one("SELECT COALESCE(SUM(qte_seche), 0) FROM stock")
    return row[0] or 0


def stock_total_humide():
    row = fetch_one("SELECT COALESCE(SUM(qte_humide), 0) FROM stock")
    return row[0] or 0


def stock_total_cu():
    row = fetch_one("SELECT COALESCE(SUM(cuivre_contenu), 0) FROM stock")
    return row[0] or 0


def get_logs(limit=200):
    return fetch_all("""
        SELECT id, timestamp, type, lot,
               qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu,
               tonnage_traite, recovery, cathodes, acide,
               revenus, cout, profit
        FROM log
        ORDER BY id DESC
        LIMIT ?
    """, (limit,))


def get_kpis():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
        SELECT COALESCE(SUM(qte_seche), 0)
        FROM log
        WHERE type='MINE'
    """)
    prod_mine = cur.fetchone()[0] or 0.0

    cur.execute("""
        SELECT COALESCE(SUM(qte_seche * teneur_cu), 0), COALESCE(SUM(qte_seche), 0)
        FROM log
        WHERE type='MINE'
    """)
    num, den = cur.fetchone()
    teneur_moy = (num / den) if den else 0.0

    stock_sec = stock_total_sec()

    cur.execute("""
        SELECT
            COALESCE(SUM(tonnage_traite), 0),
            COALESCE(SUM(cathodes), 0),
            COALESCE(SUM(acide), 0),
            COALESCE(SUM(revenus), 0),
            COALESCE(SUM(cout), 0),
            COALESCE(SUM(profit), 0)
        FROM log
        WHERE type='PROD'
    """)
    tonnage_traite, cathodes, acide_total, revenus, cout, profit = cur.fetchone()

    conso_acide = (acide_total / tonnage_traite) if tonnage_traite else 0.0
    rendement = (cathodes / prod_mine * 100) if prod_mine else 0.0

    conn.close()

    return {
        "prod_mine": prod_mine,
        "teneur_moy": teneur_moy,
        "stock_minerai": stock_sec,
        "conso_acide": conso_acide,
        "rendement": rendement,
        "prod_cathodique": cathodes,
        "revenus": revenus,
        "cout": cout,
        "profit": profit,
        "price_cu": get_param("price_cu", 9000)
    }


# =========================================================
# PERIODIC BALANCES
# =========================================================
def get_balance_report():
    rows = fetch_all("""
        SELECT timestamp, type, qte_seche, tonnage_traite, cathodes, acide, revenus, cout, profit
        FROM log
        ORDER BY timestamp ASC
    """)

    today = datetime.date.today()
    start_week = today - datetime.timedelta(days=today.weekday())
    start_month = today.replace(day=1)

    def blank():
        return {
            "mine": 0.0,
            "traitement": 0.0,
            "cathodes": 0.0,
            "acide": 0.0,
            "revenus": 0.0,
            "cout": 0.0,
            "profit": 0.0
        }

    report = {
        "journalier": blank(),
        "hebdomadaire": blank(),
        "mensuel": blank(),
    }

    for ts, typ, qte_seche, tonnage_traite, cathodes, acide, revenus, cout, profit in rows:
        try:
            d = datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").date()
        except Exception:
            continue

        periods = []
        if d == today:
            periods.append("journalier")
        if d >= start_week:
            periods.append("hebdomadaire")
        if d >= start_month:
            periods.append("mensuel")

        for p in periods:
            if typ == "MINE":
                report[p]["mine"] += qte_seche or 0.0
            elif typ == "PROD":
                report[p]["traitement"] += tonnage_traite or 0.0
                report[p]["cathodes"] += cathodes or 0.0
                report[p]["acide"] += acide or 0.0
                report[p]["revenus"] += revenus or 0.0
                report[p]["cout"] += cout or 0.0
                report[p]["profit"] += profit or 0.0

    return report


# =========================================================
# GRAPH DATA
# =========================================================
def get_graph_series():
    rows = fetch_all("""
        SELECT timestamp, type, qte_seche, tonnage_traite, cathodes, acide, profit
        FROM log
        ORDER BY id ASC
    """)

    x_labels = []
    mine = []
    stockpile = []
    acide_series = []
    cathodes_series = []
    profit_series = []

    current_stock = 0.0

    for row in rows:
        ts, typ, qte_seche, tonnage_traite, cathodes, acide, profit = row
        try:
            dt = datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
            label = dt.strftime("%d/%m %H:%M")
        except Exception:
            label = str(ts)

        qte_seche = qte_seche or 0.0
        tonnage_traite = tonnage_traite or 0.0
        cathodes = cathodes or 0.0
        acide = acide or 0.0
        profit = profit or 0.0

        if typ == "MINE":
            prod_mine_value = qte_seche
            current_stock += qte_seche
            acide_value = 0.0
            cath_value = 0.0
            profit_value = 0.0
        else:
            prod_mine_value = 0.0
            current_stock -= tonnage_traite
            if current_stock < 0:
                current_stock = 0.0
            acide_value = acide
            cath_value = cathodes
            profit_value = profit

        x_labels.append(label)
        mine.append(prod_mine_value)
        stockpile.append(current_stock)
        acide_series.append(acide_value)
        cathodes_series.append(cath_value)
        profit_series.append(profit_value)

    return {
        "x": x_labels,
        "mine": mine,
        "stockpile": stockpile,
        "acide": acide_series,
        "cathodes": cathodes_series,
        "profit": profit_series
    }


def create_single_graph(title, x, y, y_label, filename):
    if not GRAPH_AVAILABLE:
        raise RuntimeError("matplotlib n'est pas installé.")
    if not x:
        raise RuntimeError("Aucune donnée disponible pour tracer le graphique.")

    path = abs_graph_path(filename)

    plt.figure(figsize=(12, 5))
    plt.plot(range(len(x)), y, marker="o")
    plt.title(title)
    plt.xlabel("Temps")
    plt.ylabel(y_label)

    step = max(1, math.ceil(len(x) / 12))
    idx = list(range(0, len(x), step))
    if idx[-1] != len(x) - 1:
        idx.append(len(x) - 1)

    plt.xticks(idx, [x[i] for i in idx], rotation=30, ha="right")
    plt.grid(True, linestyle="--", alpha=0.5)
    plt.tight_layout()
    plt.savefig(path, dpi=150)
    plt.close()
    return path


def generate_all_graphs():
    data = get_graph_series()
    x = data["x"]

    if not x:
        raise RuntimeError("Aucune donnée historique disponible pour générer les graphiques.")

    files = []
    files.append(create_single_graph(
        "Graphique 1 : Production minière vs temps",
        x, data["mine"], "Production minière (T)", "graph_1_production_mine.png"
    ))
    files.append(create_single_graph(
        "Graphique 2 : Stockpile vs temps",
        x, data["stockpile"], "Stockpile (T sec)", "graph_2_stockpile.png"
    ))
    files.append(create_single_graph(
        "Graphique 3 : Consommation d'acide vs temps",
        x, data["acide"], "Acide (kg)", "graph_3_acide.png"
    ))
    files.append(create_single_graph(
        "Graphique 4 : Production cathodique vs temps",
        x, data["cathodes"], "Cathodes (T)", "graph_4_cathodes.png"
    ))
    files.append(create_single_graph(
        "Graphique 5 : Profit vs temps",
        x, data["profit"], "Profit ($)", "graph_5_profit.png"
    ))
    return files


# =========================================================
# SERVICE LAYER
# =========================================================
class Service:

    @staticmethod
    def reception_mine(lot, qte_humide, humidite, teneur_cu):
        lot = require_non_empty(lot, "Lot")
        qte_humide = require_positive(qte_humide, "Tonnage humide")
        humidite = require_percent_0_100(humidite, "Humidité")
        teneur_cu = require_percent_0_100(teneur_cu, "Teneur Cu")

        qte_seche = calc_dry_tonnage(qte_humide, humidite)
        if qte_seche <= 0:
            raise ValidationError("Le tonnage sec calculé est nul ou négatif. Vérifie humidité et tonnage.")

        cuivre_contenu = calc_contained_cu(qte_seche, teneur_cu)

        conn = get_conn()
        cur = conn.cursor()
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cur.execute("""
            SELECT qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu
            FROM stock
            WHERE lot=?
        """, (lot,))
        row = cur.fetchone()

        if row:
            old_qh, old_h, old_qs, old_t, old_cu = row

            new_qh = old_qh + qte_humide
            new_qs = old_qs + qte_seche
            new_cu = old_cu + cuivre_contenu
            new_h = ((old_qh * old_h) + (qte_humide * humidite)) / new_qh if new_qh else 0.0
            new_t = (new_cu / new_qs) * 100 if new_qs else 0.0

            cur.execute("""
                UPDATE stock
                SET qte_humide=?, humidite=?, qte_seche=?, teneur_cu=?, cuivre_contenu=?, date=?
                WHERE lot=?
            """, (new_qh, new_h, new_qs, new_t, new_cu, now, lot))
        else:
            cur.execute("""
                INSERT INTO stock(lot, qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu, date)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (lot, qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu, now))

        cur.execute("""
            INSERT INTO log(
                timestamp, type, lot,
                qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu,
                tonnage_traite, recovery, cathodes, acide, revenus, cout, profit
            )
            VALUES (?, 'MINE', ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, 0, 0)
        """, (now, lot, qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu))

        conn.commit()
        conn.close()

        return (
            f"Réception enregistrée | lot={lot} | humide={qte_humide:.2f} T | "
            f"humidité={humidite:.2f}% | sec={qte_seche:.2f} T | "
            f"teneur Cu={teneur_cu:.2f}% | Cu contenu={cuivre_contenu:.2f} T"
        )

    @staticmethod
    def traitement_usine(lot, tonnage_traite, acide, recovery=None):
        lot = require_non_empty(lot, "Lot")
        tonnage_traite = require_positive(tonnage_traite, "Tonnage à traiter")
        acide = require_non_negative(acide, "Acide")

        if recovery is None or str(recovery).strip() == "":
            recovery = get_param("recovery_default", 85)
        else:
            recovery = require_percent_0_100(recovery, "Récupération")

        conn = get_conn()
        cur = conn.cursor()

        cur.execute("""
            SELECT qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu
            FROM stock
            WHERE lot=?
        """, (lot,))
        row = cur.fetchone()

        if not row:
            conn.close()
            raise ValidationError("Lot introuvable dans le stockpile.")

        qh_stock, hum_stock, qs_stock, teneur_stock, cu_stock = row

        if tonnage_traite > qs_stock:
            conn.close()
            raise ValidationError(
                f"Tonnage traité ({tonnage_traite:.2f} T) > stock sec disponible ({qs_stock:.2f} T)."
            )

        cuivre_alimente = tonnage_traite * (teneur_stock / 100.0)
        cathodes = cuivre_alimente * (recovery / 100.0)

        price = get_param("price_cu", 9000)
        cost_ton = get_param("cost_ton", 5)
        cost_acid = get_param("cost_acid", 1.2)

        revenus = cathodes * price
        cout = tonnage_traite * cost_ton + acide * cost_acid
        profit = revenus - cout

        ratio = tonnage_traite / qs_stock if qs_stock else 0.0
        qh_removed = qh_stock * ratio
        cu_removed = cu_stock * ratio

        qh_new = qh_stock - qh_removed
        qs_new = qs_stock - tonnage_traite
        cu_new = cu_stock - cu_removed

        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if qs_new <= 1e-9:
            cur.execute("DELETE FROM stock WHERE lot=?", (lot,))
        else:
            teneur_new = (cu_new / qs_new) * 100 if qs_new else 0.0
            cur.execute("""
                UPDATE stock
                SET qte_humide=?, qte_seche=?, cuivre_contenu=?, teneur_cu=?, date=?
                WHERE lot=?
            """, (qh_new, qs_new, cu_new, teneur_new, now, lot))

        cur.execute("""
            INSERT INTO log(
                timestamp, type, lot,
                qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu,
                tonnage_traite, recovery, cathodes, acide, revenus, cout, profit
            )
            VALUES (?, 'PROD', ?, 0, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            now, lot,
            teneur_stock, cuivre_alimente,
            tonnage_traite, recovery, cathodes, acide, revenus, cout, profit
        ))

        conn.commit()
        conn.close()

        return (
            f"Traitement validé | lot={lot} | traité={tonnage_traite:.2f} T sec | "
            f"teneur={teneur_stock:.2f}% Cu | récupération={recovery:.2f}% | "
            f"cathodes={cathodes:.2f} T | revenus={revenus:.2f} $ | coût={cout:.2f} $ | profit={profit:.2f} $"
        )

    @staticmethod
    def update_copper_price(new_price):
        new_price = require_positive(new_price, "Nouveau prix cuivre ($/t)")
        set_param("price_cu", new_price)
        return f"Prix du cuivre mis à jour : {new_price:.2f} $/t"

    @staticmethod
    def delete_lot(lot):
        lot = require_non_empty(lot, "Lot")
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("SELECT lot FROM stock WHERE lot=?", (lot,))
        row = cur.fetchone()
        if not row:
            conn.close()
            raise ValidationError("Lot introuvable dans le stockpile.")

        cur.execute("DELETE FROM stock WHERE lot=?", (lot,))
        conn.commit()
        conn.close()
        return f"Lot supprimé du stockpile : {lot}"

    @staticmethod
    def reset_all():
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("DELETE FROM stock")
        cur.execute("DELETE FROM log")
        conn.commit()
        conn.close()
        return "Réinitialisation complète effectuée : stockpile + historique vidés."

    @staticmethod
    def export_csv(filepath=None):
        if filepath is None:
            filepath = abs_report_path("rapport_copperflow_v8.csv")

        logs = fetch_all("""
            SELECT id, timestamp, type, lot,
                   qte_humide, humidite, qte_seche, teneur_cu, cuivre_contenu,
                   tonnage_traite, recovery, cathodes, acide, revenus, cout, profit
            FROM log
            ORDER BY id ASC
        """)
        balances = get_balance_report()

        with open(filepath, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)

            w.writerow(["COPPERFLOW V8 - HISTORIQUE COMPLET"])
            w.writerow([
                "ID", "Timestamp", "Type", "Lot",
                "Qte humide", "Humidite", "Qte seche", "Teneur Cu", "Cu contenu",
                "Tonnage traite", "Recovery", "Cathodes", "Acide", "Revenus", "Cout", "Profit"
            ])
            for r in logs:
                w.writerow(r)

            def write_balance_block(title, data):
                w.writerow([])
                w.writerow([title])
                w.writerow(["Production mine (T sec)", data["mine"]])
                w.writerow(["Traitement (T sec)", data["traitement"]])
                w.writerow(["Cathodes (T)", data["cathodes"]])
                w.writerow(["Acide (kg)", data["acide"]])
                w.writerow(["Revenus ($)", data["revenus"]])
                w.writerow(["Coût ($)", data["cout"]])
                w.writerow(["Profit ($)", data["profit"]])

            write_balance_block("BILAN JOURNALIER", balances["journalier"])
            write_balance_block("BILAN HEBDOMADAIRE", balances["hebdomadaire"])
            write_balance_block("BILAN MENSUEL", balances["mensuel"])

        return filepath

    @staticmethod
    def export_pdf_production(filepath=None):
        if not PDF_AVAILABLE:
            return False, "reportlab non installé. Impossible de générer le PDF."

        if filepath is None:
            filepath = abs_report_path("rapport_production_v8.pdf")

        k = get_kpis()
        stock = get_stock_rows()
        logs = get_logs(40)

        doc = SimpleDocTemplate(filepath, pagesize=A4)
        styles = getSampleStyleSheet()
        story = []

        story.append(Paragraph("COPPERFLOW V8 - Rapport de Production", styles["Title"]))
        story.append(Spacer(1, 10))
        story.append(Paragraph(
            f"Généré le {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            styles["Normal"]
        ))
        story.append(Spacer(1, 10))

        story.append(Paragraph("1. KPI de production", styles["Heading2"]))
        data1 = [
            ["Indicateur", "Valeur"],
            ["Production mine (T/j)", f"{k['prod_mine']:.2f}"],
            ["Teneur moyenne (%)", f"{k['teneur_moy']:.2f}"],
            ["Stock minerai (T sec)", f"{k['stock_minerai']:.2f}"],
            ["Consommation acide (kg/T)", f"{k['conso_acide']:.2f}"],
            ["Rendement (%)", f"{k['rendement']:.2f}"],
            ["Production cathodique (T/j)", f"{k['prod_cathodique']:.2f}"],
            ["Prix cuivre ($/t)", f"{k['price_cu']:.2f}"],
        ]
        t1 = Table(data1, colWidths=[260, 180])
        t1.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), rl_colors.grey),
            ("TEXTCOLOR", (0, 0), (-1, 0), rl_colors.whitesmoke),
            ("GRID", (0, 0), (-1, -1), 1, rl_colors.black),
        ]))
        story.append(t1)
        story.append(Spacer(1, 12))

        story.append(Paragraph("2. Stockpile", styles["Heading2"]))
        stock_data = [["Lot", "Humide(T)", "Humidité(%)", "Sec(T)", "Teneur Cu(%)", "Cu contenu(T)", "Date"]]
        for s in stock:
            stock_data.append([
                str(s[0]),
                f"{s[1]:.2f}",
                f"{s[2]:.2f}",
                f"{s[3]:.2f}",
                f"{s[4]:.2f}",
                f"{s[5]:.2f}",
                str(s[6])
            ])
        if len(stock_data) == 1:
            stock_data.append(["-", "0", "0", "0", "0", "0", "-"])

        t2 = Table(stock_data, colWidths=[55, 55, 55, 50, 55, 60, 120])
        t2.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), rl_colors.lightgrey),
            ("GRID", (0, 0), (-1, -1), 1, rl_colors.black),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
        ]))
        story.append(t2)
        story.append(Spacer(1, 12))

        story.append(Paragraph("3. Historique récent", styles["Heading2"]))
        hist = [["Date", "Type", "Lot", "Qte sèche", "Teneur", "Traité", "Cathodes", "Profit"]]
        for r in reversed(logs):
            hist.append([
                str(r[1]),
                str(r[2]),
                str(r[3]),
                f"{r[6]:.2f}",
                f"{r[7]:.2f}",
                f"{r[9]:.2f}",
                f"{r[11]:.2f}",
                f"{r[15]:.2f}"
            ])
        t3 = Table(hist, colWidths=[95, 40, 45, 50, 45, 45, 50, 50])
        t3.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), rl_colors.lightgrey),
            ("GRID", (0, 0), (-1, -1), 1, rl_colors.black),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
        ]))
        story.append(t3)

        doc.build(story)
        return True, filepath

    @staticmethod
    def export_pdf_finance(filepath=None):
        if not PDF_AVAILABLE:
            return False, "reportlab non installé. Impossible de générer le PDF."

        if filepath is None:
            filepath = abs_report_path("rapport_financier_v8.pdf")

        k = get_kpis()
        balances = get_balance_report()

        doc = SimpleDocTemplate(filepath, pagesize=A4)
        styles = getSampleStyleSheet()
        story = []

        story.append(Paragraph("COPPERFLOW V8 - Rapport Financier", styles["Title"]))
        story.append(Spacer(1, 10))
        story.append(Paragraph(
            f"Généré le {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            styles["Normal"]
        ))
        story.append(Spacer(1, 10))

        story.append(Paragraph("1. Synthèse financière", styles["Heading2"]))
        data1 = [
            ["Indicateur", "Valeur"],
            ["Prix cuivre ($/t)", f"{k['price_cu']:.2f}"],
            ["Revenus ($)", f"{k['revenus']:.2f}"],
            ["Coût ($)", f"{k['cout']:.2f}"],
            ["Profit ($)", f"{k['profit']:.2f}"],
        ]
        t1 = Table(data1, colWidths=[260, 180])
        t1.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), rl_colors.grey),
            ("TEXTCOLOR", (0, 0), (-1, 0), rl_colors.whitesmoke),
            ("GRID", (0, 0), (-1, -1), 1, rl_colors.black),
        ]))
        story.append(t1)
        story.append(Spacer(1, 12))

        story.append(Paragraph("2. Bilans périodiques", styles["Heading2"]))
        bal = [
            ["Période", "Revenus", "Coût", "Profit"],
            ["Journalier", f"{balances['journalier']['revenus']:.2f}", f"{balances['journalier']['cout']:.2f}", f"{balances['journalier']['profit']:.2f}"],
            ["Hebdomadaire", f"{balances['hebdomadaire']['revenus']:.2f}", f"{balances['hebdomadaire']['cout']:.2f}", f"{balances['hebdomadaire']['profit']:.2f}"],
            ["Mensuel", f"{balances['mensuel']['revenus']:.2f}", f"{balances['mensuel']['cout']:.2f}", f"{balances['mensuel']['profit']:.2f}"],
        ]
        t2 = Table(bal, colWidths=[140, 120, 120, 120])
        t2.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), rl_colors.lightgrey),
            ("GRID", (0, 0), (-1, -1), 1, rl_colors.black),
        ]))
        story.append(t2)

        doc.build(story)
        return True, filepath


# =========================================================
# ALERTS / OPTIMIZATION
# =========================================================
def get_alerts():
    k = get_kpis()
    alerts = []

    if 0 < k["stock_minerai"] < 10:
        alerts.append("ALERTE : stockpile faible (< 10 T sec)")
    if 0 < k["rendement"] < 65:
        alerts.append("ALERTE : rendement faible (< 65%)")
    if k["conso_acide"] > 45:
        alerts.append("ALERTE : consommation d'acide excessive (> 45 kg/T)")
    if not alerts:
        alerts.append("Aucune alerte active.")

    return alerts


def get_optimization_text():
    k = get_kpis()
    stock = k["stock_minerai"]
    teneur = k["teneur_moy"]

    if stock <= 0 or teneur <= 0:
        return (
            "=== OPTIMISATION ===\n"
            "Débit optimal : indisponible\n"
            "Profit maximal : indisponible\n"
            "Cause : stockpile vide ou teneur moyenne nulle."
        )

    debit_opt = stock * 0.12
    recovery = get_param("recovery_default", 85) / 100.0
    price = get_param("price_cu", 9000)
    profit_theorique = debit_opt * (teneur / 100.0) * recovery * price

    return (
        "=== OPTIMISATION ===\n"
        f"Débit optimal estimé : {debit_opt:.2f} T/h\n"
        f"Profit théorique maximal : {profit_theorique:.2f} $/h"
    )


# =========================================================
# TEXT BUILDERS
# =========================================================
def build_kpi_text():
    k = get_kpis()
    lines = [
        "=== KPI TEMPS RÉEL ===",
        f"Prix cuivre ($/t)           : {k['price_cu']:.2f}",
        f"Production mine (T/j)       : {k['prod_mine']:.2f}",
        f"Teneur moyenne (%)          : {k['teneur_moy']:.2f}",
        f"Stock minerai (T sec)       : {k['stock_minerai']:.2f}",
        f"Consommation acide (kg/T)   : {k['conso_acide']:.2f}",
        f"Rendement (%)               : {k['rendement']:.2f}",
        f"Production cathodique (T/j) : {k['prod_cathodique']:.2f}",
        f"Revenus ($)                 : {k['revenus']:.2f}",
        f"Coût ($)                    : {k['cout']:.2f}",
        f"Profit ($)                  : {k['profit']:.2f}",
        "",
        "=== ALERTES ==="
    ]
    lines.extend(get_alerts())
    lines.append("")
    lines.append(get_optimization_text())
    return "\n".join(lines)


def build_stock_text():
    rows = get_stock_rows()
    if not rows:
        return "=== ETAT DU STOCKPILE ===\nStockpile vide."

    lines = ["=== ETAT DU STOCKPILE ==="]
    for r in rows:
        lines.append(
            f"Lot={r[0]} | Humide={r[1]:.2f} T | H={r[2]:.2f}% | "
            f"Sec={r[3]:.2f} T | Cu={r[4]:.2f}% | Cu contenu={r[5]:.2f} T | Date={r[6]}"
        )
    return "\n".join(lines)


def build_history_text(limit=100):
    rows = get_logs(limit)
    if not rows:
        return "=== HISTORIQUE ===\nAucune opération enregistrée."

    lines = ["=== HISTORIQUE DES OPÉRATIONS ==="]
    for r in rows:
        lines.append(
            f"[{r[1]}] {r[2]} | lot={r[3]} | qh={r[4]:.2f} | H={r[5]:.2f} | "
            f"qs={r[6]:.2f} | Cu%={r[7]:.2f} | Cu_cont={r[8]:.2f} | "
            f"traité={r[9]:.2f} | rec={r[10]:.2f}% | cath={r[11]:.2f} | "
            f"acide={r[12]:.2f} | rev={r[13]:.2f} | coût={r[14]:.2f} | profit={r[15]:.2f}"
        )
    return "\n".join(lines)


def build_balance_text():
    b = get_balance_report()
    lines = ["=== BILANS PÉRIODIQUES ==="]
    for label in ["journalier", "hebdomadaire", "mensuel"]:
        x = b[label]
        lines.extend([
            "",
            f"--- {label.upper()} ---",
            f"Production mine (T sec) : {x['mine']:.2f}",
            f"Traitement (T sec)      : {x['traitement']:.2f}",
            f"Cathodes (T)            : {x['cathodes']:.2f}",
            f"Acide (kg)              : {x['acide']:.2f}",
            f"Revenus ($)             : {x['revenus']:.2f}",
            f"Coût ($)                : {x['cout']:.2f}",
            f"Profit ($)              : {x['profit']:.2f}",
        ])
    return "\n".join(lines)


# =========================================================
# SIMULATION
# =========================================================
SIMULATION_ON = True

def simulation_loop():
    while SIMULATION_ON:
        time.sleep(6)
        try:
            rows = get_stock_rows()
            if not rows:
                continue

            lot = rows[0][0]
            qte_sec = rows[0][3]

            if qte_sec > 0.5:
                try:
                    Service.traitement_usine(lot, 0.30, 12, None)
                except Exception:
                    pass
        except Exception:
            pass


# =========================================================
# UI HELPERS
# =========================================================
def make_card(title, value, bg, text_color="white", width=220):
    return ft.Container(
        content=ft.Column([
            ft.Text(title, size=12, weight=ft.FontWeight.BOLD, color=text_color),
            ft.Text(value, size=20, weight=ft.FontWeight.BOLD, color=text_color),
        ], spacing=4),
        padding=12,
        border_radius=10,
        bgcolor=bg,
        width=width
    )


def build_stock_table():
    rows = get_stock_rows()
    table = ft.DataTable(
        columns=[
            ft.DataColumn(ft.Text("Lot")),
            ft.DataColumn(ft.Text("Humide (T)")),
            ft.DataColumn(ft.Text("Humidité (%)")),
            ft.DataColumn(ft.Text("Sec (T)")),
            ft.DataColumn(ft.Text("Cu (%)")),
            ft.DataColumn(ft.Text("Cu contenu (T)")),
            ft.DataColumn(ft.Text("Date")),
        ],
        rows=[]
    )

    for r in rows:
        table.rows.append(
            ft.DataRow(cells=[
                ft.DataCell(ft.Text(str(r[0]))),
                ft.DataCell(ft.Text(f"{r[1]:.2f}")),
                ft.DataCell(ft.Text(f"{r[2]:.2f}")),
                ft.DataCell(ft.Text(f"{r[3]:.2f}")),
                ft.DataCell(ft.Text(f"{r[4]:.2f}")),
                ft.DataCell(ft.Text(f"{r[5]:.2f}")),
                ft.DataCell(ft.Text(str(r[6]))),
            ])
        )
    return table


def build_history_table(limit=100):
    rows = get_logs(limit)
    table = ft.DataTable(
        columns=[
            ft.DataColumn(ft.Text("Date")),
            ft.DataColumn(ft.Text("Type")),
            ft.DataColumn(ft.Text("Lot")),
            ft.DataColumn(ft.Text("QH")),
            ft.DataColumn(ft.Text("H%")),
            ft.DataColumn(ft.Text("QS")),
            ft.DataColumn(ft.Text("Cu%")),
            ft.DataColumn(ft.Text("Traité")),
            ft.DataColumn(ft.Text("Rec%")),
            ft.DataColumn(ft.Text("Cath")),
            ft.DataColumn(ft.Text("Profit")),
        ],
        rows=[]
    )

    for r in rows:
        table.rows.append(
            ft.DataRow(cells=[
                ft.DataCell(ft.Text(str(r[1]))),
                ft.DataCell(ft.Text(str(r[2]))),
                ft.DataCell(ft.Text(str(r[3]))),
                ft.DataCell(ft.Text(f"{r[4]:.2f}")),
                ft.DataCell(ft.Text(f"{r[5]:.2f}")),
                ft.DataCell(ft.Text(f"{r[6]:.2f}")),
                ft.DataCell(ft.Text(f"{r[7]:.2f}")),
                ft.DataCell(ft.Text(f"{r[9]:.2f}")),
                ft.DataCell(ft.Text(f"{r[10]:.2f}")),
                ft.DataCell(ft.Text(f"{r[11]:.2f}")),
                ft.DataCell(ft.Text(f"{r[15]:.2f}")),
            ])
        )
    return table


# =========================================================
# MAIN UI
# =========================================================
def main(page: ft.Page):
    ensure_dirs()
    init_db()

    page.title = "COPPERFLOW SCADA V8"
    page.theme_mode = ft.ThemeMode.DARK
    page.scroll = ft.ScrollMode.AUTO
    page.padding = 10
    page.bgcolor = "#08111f"
    page.window_width = 1600
    page.window_height = 920

    BG = "#08111f"
    PANEL = "#111827"
    PANEL2 = "#1f2937"
    CONSOLE_BG = "#020617"
    TEXT = "#e5e7eb"
    CYAN = "#06b6d4"
    BLUE = "#2563eb"
    GREEN = "#16a34a"
    ORANGE = "#d97706"
    RED = "#dc2626"
    PURPLE = "#7c3aed"
    TEAL = "#0f766e"

    title = ft.Text("COPPERFLOW SCADA V8", size=24, weight=ft.FontWeight.BOLD, color=TEXT)
    subtitle = ft.Text(
        "Système intégré de gestion d’une usine hydrométallurgique de cuivre",
        color="#94a3b8"
    )

    status_text = ft.Text("État : système prêt", color=GREEN, weight=ft.FontWeight.BOLD)

    def refresh_status():
        alerts = get_alerts()
        if alerts and alerts[0] != "Aucune alerte active.":
            status_text.value = "État : alerte active"
            status_text.color = ORANGE
        else:
            status_text.value = "État : système stable"
            status_text.color = GREEN

    kpi_cards = ft.Row(wrap=True, spacing=10)

    def refresh_kpi_cards():
        k = get_kpis()
        kpi_cards.controls = [
            make_card("Prix Cuivre ($/t)", f"{k['price_cu']:.2f}", ORANGE),
            make_card("Production mine (T/j)", f"{k['prod_mine']:.2f}", BLUE),
            make_card("Teneur moyenne (%)", f"{k['teneur_moy']:.2f}", PURPLE),
            make_card("Stock minerai (T sec)", f"{k['stock_minerai']:.2f}", TEAL),
            make_card("Conso acide (kg/T)", f"{k['conso_acide']:.2f}", ORANGE),
            make_card("Rendement (%)", f"{k['rendement']:.2f}", PURPLE),
            make_card("Production cathodique", f"{k['prod_cathodique']:.2f}", CYAN, text_color="black"),
            make_card("Revenus ($)", f"{k['revenus']:.2f}", GREEN),
            make_card("Profit ($)", f"{k['profit']:.2f}", RED if k["profit"] < 0 else GREEN),
        ]

    console = ft.TextField(
        value="Console du système prête.\n",
        multiline=True,
        min_lines=30,
        max_lines=40,
        read_only=True,
        expand=True,
        bgcolor=CONSOLE_BG,
        color="#e2e8f0",
        border_color=CYAN,
        text_size=13
    )

    def console_write(msg):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        console.value += f"[{ts}] {msg}\n"
        refresh_kpi_cards()
        refresh_status()
        page.update()

    def console_set(msg):
        console.value = msg
        refresh_kpi_cards()
        refresh_status()
        page.update()

    def clear_console(e=None):
        console.value = ""
        page.update()

    # ---------- forms ----------
    f_lot_mine = ft.TextField(label="Lot", width=260, hint_text="Ex: MINE-A-001")
    f_qh_mine = ft.TextField(label="Tonnage humide (T)", width=260, hint_text="Ex: 120")
    f_h_mine = ft.TextField(label="Humidité (%)", width=260, hint_text="0 à 100")
    f_t_mine = ft.TextField(label="Teneur Cu (%)", width=260, hint_text="0 à 100")

    f_lot_prod = ft.TextField(label="Lot à traiter", width=260, hint_text="Ex: MINE-A-001")
    f_qs_prod = ft.TextField(label="Tonnage sec à traiter (T)", width=260, hint_text="Ex: 20")
    f_ac_prod = ft.TextField(label="Acide consommé (kg)", width=260, hint_text="Ex: 250")
    f_rec_prod = ft.TextField(label="Récupération (%) [optionnel]", width=260, hint_text="laisser vide = valeur par défaut")

    f_delete_lot = ft.TextField(label="Lot à supprimer", width=260, hint_text="Ex: MINE-A-001")
    f_price = ft.TextField(label="Nouveau prix cuivre ($/t)", width=260, hint_text="Ex: 9500")

    center_panel = ft.Column(scroll=ft.ScrollMode.AUTO, spacing=10)

    # =====================================================
    # ACTIONS
    # =====================================================
    def action_reception(e=None):
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("1) Réception mine → stockpile", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Text(
                "Entrer un lot de minerai avec tonnage humide, humidité et teneur Cu.\n"
                "Le système calcule automatiquement le tonnage sec et le cuivre contenu.",
                color="#cbd5e1"
            ),
            f_lot_mine,
            f_qh_mine,
            f_h_mine,
            f_t_mine,
            ft.ElevatedButton("Enregistrer la réception", on_click=do_reception, bgcolor=CYAN, color="black")
        ])
        page.update()

    def do_reception(e=None):
        try:
            msg = Service.reception_mine(
                f_lot_mine.value,
                f_qh_mine.value,
                f_h_mine.value,
                f_t_mine.value
            )
            console_write(msg)
        except ValidationError as ex:
            console_write(f"Erreur métier : {ex}")
        except Exception as ex:
            console_write(f"Erreur système : {ex}")

    def action_traitement(e=None):
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("2) Stockpile → traitement hydrométallurgique", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Text(
                "Entrer un tonnage sec à traiter, la consommation d’acide et éventuellement la récupération.\n"
                "Le système calcule cathodes, revenus, coût et profit.",
                color="#cbd5e1"
            ),
            f_lot_prod,
            f_qs_prod,
            f_ac_prod,
            f_rec_prod,
            ft.ElevatedButton("Lancer le traitement", on_click=do_traitement, bgcolor=CYAN, color="black")
        ])
        page.update()

    def do_traitement(e=None):
        try:
            msg = Service.traitement_usine(
                f_lot_prod.value,
                f_qs_prod.value,
                f_ac_prod.value,
                f_rec_prod.value
            )
            console_write(msg)
        except ValidationError as ex:
            console_write(f"Erreur métier : {ex}")
        except Exception as ex:
            console_write(f"Erreur système : {ex}")

    def action_stockpile(e=None):
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("3) État du stockpile", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Container(
                content=ft.Column([build_stock_table()], scroll=ft.ScrollMode.AUTO),
                bgcolor=PANEL2,
                padding=10,
                border_radius=8
            )
        ])
        console_set(build_stock_text())

    def action_kpi(e=None):
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("4) KPI temps réel", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Container(
                content=ft.Text(build_kpi_text(), selectable=True),
                bgcolor=PANEL2,
                padding=10,
                border_radius=8
            )
        ])
        console_set(build_kpi_text())

    def action_historique(e=None):
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("5) Historique", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Container(
                content=ft.Column([build_history_table(120)], scroll=ft.ScrollMode.AUTO),
                bgcolor=PANEL2,
                padding=10,
                border_radius=8
            )
        ])
        console_set(build_history_text(120))

    def action_csv(e=None):
        try:
            path = Service.export_csv()
            ok, result = open_file(path)
            if ok:
                console_write(f"Rapport CSV généré et ouvert : {result}")
            else:
                console_write(f"Rapport CSV généré : {path} | ouverture impossible : {result}")
        except Exception as ex:
            console_write(f"Erreur export CSV : {ex}")

    def action_pdf_prod(e=None):
        try:
            ok, result = Service.export_pdf_production()
            if ok:
                opened, msg = open_file(result)
                if opened:
                    console_write(f"Rapport PDF production généré et ouvert : {msg}")
                else:
                    console_write(f"PDF généré : {result} | ouverture impossible : {msg}")
            else:
                console_write(result)
        except Exception as ex:
            console_write(f"Erreur PDF production : {ex}")

    def action_pdf_fin(e=None):
        try:
            ok, result = Service.export_pdf_finance()
            if ok:
                opened, msg = open_file(result)
                if opened:
                    console_write(f"Rapport PDF financier généré et ouvert : {msg}")
                else:
                    console_write(f"PDF généré : {result} | ouverture impossible : {msg}")
            else:
                console_write(result)
        except Exception as ex:
            console_write(f"Erreur PDF financier : {ex}")

    def action_bilans(e=None):
        txt = build_balance_text()
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("Bilans périodiques", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Container(
                content=ft.Text(txt, selectable=True),
                bgcolor=PANEL2,
                padding=10,
                border_radius=8
            )
        ])
        console_set(txt)

    def action_graphs(e=None):
        try:
            files = generate_all_graphs()
            center_panel.controls.clear()

            items = [
                ft.Text("Graphiques générés", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
                ft.Text(
                    "Les 5 graphiques ont été enregistrés dans le dossier reports/graphs. "
                    "Tu peux aussi les ouvrir individuellement avec les boutons ci-dessous.",
                    color="#cbd5e1"
                )
            ]

            graph_names = [
                "Graphique 1 : Production minière vs temps",
                "Graphique 2 : Stockpile vs temps",
                "Graphique 3 : Consommation d'acide vs temps",
                "Graphique 4 : Production cathodique vs temps",
                "Graphique 5 : Profit vs temps",
            ]

            for i, path in enumerate(files):
                p = path
                items.append(
                    ft.Row([
                        ft.Text(graph_names[i], color=TEXT, expand=True),
                        ft.ElevatedButton(
                            "Ouvrir",
                            on_click=lambda e, pp=p: open_graph(pp),
                            bgcolor=CYAN,
                            color="black"
                        )
                    ])
                )

            center_panel.controls.extend(items)
            console_write("Les 5 graphiques ont été générés avec succès.")
            page.update()
        except Exception as ex:
            console_write(f"Erreur génération graphiques : {ex}")

    def open_graph(path):
        ok, msg = open_file(path)
        if ok:
            console_write(f"Graphique ouvert : {msg}")
        else:
            console_write(f"Impossible d'ouvrir le graphique : {msg}")

    def action_delete_lot(e=None):
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("Suppression d’un lot du stockpile", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Text("Entre le numéro / nom du lot à supprimer du stockpile.", color="#cbd5e1"),
            f_delete_lot,
            ft.ElevatedButton("Supprimer le lot", on_click=do_delete_lot, bgcolor=RED, color="white")
        ])
        page.update()

    def do_delete_lot(e=None):
        try:
            msg = Service.delete_lot(f_delete_lot.value)
            console_write(msg)
        except ValidationError as ex:
            console_write(f"Erreur métier : {ex}")
        except Exception as ex:
            console_write(f"Erreur système : {ex}")

    def action_reset(e=None):
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("Réinitialisation complète", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Text(
                "Cette action supprime tout le stockpile et tout l’historique des opérations.",
                color="#fca5a5"
            ),
            ft.ElevatedButton("CONFIRMER LA RÉINITIALISATION", on_click=do_reset, bgcolor=RED, color="white")
        ])
        page.update()

    def do_reset(e=None):
        try:
            msg = Service.reset_all()
            console_write(msg)
        except Exception as ex:
            console_write(f"Erreur réinitialisation : {ex}")

    def action_price(e=None):
        current_price = get_param("price_cu", 9000)
        center_panel.controls.clear()
        center_panel.controls.extend([
            ft.Text("Modifier le prix d’une tonne de cuivre", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Text(f"Prix actuel : {current_price:.2f} $/t", color="#cbd5e1"),
            f_price,
            ft.ElevatedButton("Mettre à jour le prix", on_click=do_update_price, bgcolor=ORANGE, color="black")
        ])
        page.update()

    def do_update_price(e=None):
        try:
            msg = Service.update_copper_price(f_price.value)
            console_write(msg)
        except ValidationError as ex:
            console_write(f"Erreur métier : {ex}")
        except Exception as ex:
            console_write(f"Erreur système : {ex}")

    # ---------- MENU ----------
    menu = ft.Column(
        spacing=8,
        controls=[
            ft.Text("MENU", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.ElevatedButton("1) Réception Mine vers stockpile", on_click=action_reception, width=320),
            ft.ElevatedButton("2) Stockpile vers traitement", on_click=action_traitement, width=320),
            ft.ElevatedButton("3) Affichage état du stockpile", on_click=action_stockpile, width=320),
            ft.ElevatedButton("4) Affichage KPI", on_click=action_kpi, width=320),
            ft.ElevatedButton("5) Affichage historique", on_click=action_historique, width=320),
            ft.ElevatedButton("6) Générer rapport CSV", on_click=action_csv, width=320),
            ft.ElevatedButton("7) Générer rapport PDF production", on_click=action_pdf_prod, width=320),
            ft.ElevatedButton("8) Générer rapport PDF financier", on_click=action_pdf_fin, width=320),
            ft.ElevatedButton("9) Vider la zone du résultat", on_click=clear_console, width=320),

            ft.Divider(),
            ft.Text("OUTILS", size=16, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.ElevatedButton("10) Afficher bilans journalier / hebdo / mensuel", on_click=action_bilans, width=320),
            ft.ElevatedButton("11) Afficher les 5 graphiques", on_click=action_graphs, width=320),
            ft.ElevatedButton("12) Supprimer un lot par son numéro", on_click=action_delete_lot, width=320),
            ft.ElevatedButton("13) Réinitialiser tout le système", on_click=action_reset, width=320, bgcolor=RED, color="white"),
            ft.ElevatedButton("14) Modifier prix Cuivre ($/t)", on_click=action_price, width=320, bgcolor=ORANGE, color="black"),
        ]
    )

    left_panel = ft.Container(
        content=menu,
        bgcolor=PANEL,
        padding=12,
        border_radius=10,
        width=350
    )

    center_container = ft.Container(
        content=center_panel,
        bgcolor=PANEL,
        padding=12,
        border_radius=10,
        width=620
    )

    right_panel = ft.Container(
        content=ft.Column([
            ft.Text("CONSOLE DU SYSTÈME", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
            console
        ]),
        bgcolor=PANEL,
        padding=12,
        border_radius=10,
        expand=True
    )

    refresh_kpi_cards()
    refresh_status()

    page.add(
        ft.Column([
            title,
            subtitle,
            status_text,
            kpi_cards,
            ft.Row(
                [
                    left_panel,
                    center_container,
                    right_panel
                ],
                vertical_alignment=ft.CrossAxisAlignment.START
            )
        ], spacing=12)
    )

    action_reception()
    console_write("COPPERFLOW V8 démarré.")
    console_write("Validation métier active : teneur, humidité, tonnage, récupération et cohérence stockpile.")
    console_write("Stockpile géré en tonnage sec + cuivre contenu.")
    console_write("Graphiques, bilans, rapports, suppression de lot, réinitialisation et modification du prix Cuivre activés.")

    def ui_refresh_loop():
        while True:
            time.sleep(5)
            try:
                refresh_kpi_cards()
                refresh_status()
                page.update()
            except Exception:
                pass

    threading.Thread(target=simulation_loop, daemon=True).start()
    threading.Thread(target=ui_refresh_loop, daemon=True).start()


ft.app(target=main)