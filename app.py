import os
import sqlite3
from functools import wraps
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, flash, session, abort

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")
DB_PATH = os.environ.get("WISHLIST_DB", "wishlist.db")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "change-me")
CARD_NUMBER = os.environ.get("CARD_NUMBER", "")
MONOBANK_LINK = "https://send.monobank.ua/jar/2sQVMRp8fD"

CATEGORIES = ["Техніка", "Одяг", "Аксесуари", "Для дому", "Хобі", "Враження", "Інше"]

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS gifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                category TEXT NOT NULL DEFAULT 'Інше',
                price TEXT DEFAULT '',
                image_url TEXT DEFAULT '',
                shop_url TEXT DEFAULT '',
                target_amount REAL DEFAULT 0,
                jar_url TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS contributions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                gift_id INTEGER NOT NULL,
                person_name TEXT NOT NULL,
                amount REAL NOT NULL,
                confirmed INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(gift_id) REFERENCES gifts(id) ON DELETE CASCADE
            )
        """)
        # Migrate databases created by the earlier Wishlist version.
        gift_columns = {row["name"] for row in con.execute("PRAGMA table_info(gifts)").fetchall()}
        if "target_amount" not in gift_columns:
            con.execute("ALTER TABLE gifts ADD COLUMN target_amount REAL DEFAULT 0")
        if "jar_url" not in gift_columns:
            con.execute("ALTER TABLE gifts ADD COLUMN jar_url TEXT DEFAULT ''")
        con.execute("""
            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                gift_id INTEGER NOT NULL UNIQUE,
                person_name TEXT NOT NULL,
                note TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(gift_id) REFERENCES gifts(id) ON DELETE CASCADE
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS suggestions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                person_name TEXT NOT NULL,
                link TEXT DEFAULT '',
                note TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    return wrapper

@app.route("/")
def index():
    category = request.args.get("category", "").strip()
    query = request.args.get("q", "").strip()
    sql = """
        SELECT gifts.*, bookings.person_name AS booked_by
        FROM gifts LEFT JOIN bookings ON bookings.gift_id = gifts.id
        WHERE 1=1
    """
    params = []
    if category:
        sql += " AND gifts.category = ?"
        params.append(category)
    if query:
        sql += " AND (gifts.title LIKE ? OR gifts.description LIKE ?)"
        params.extend([f"%{query}%", f"%{query}%"])
    sql += " ORDER BY gifts.created_at DESC"
    with db() as con:
        gifts = con.execute(sql, params).fetchall()
        enriched = []
        for gift in gifts:
            confirmed = con.execute(
                "SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS people FROM contributions WHERE gift_id=? AND confirmed=1",
                (gift["id"],)
            ).fetchone()
            enriched.append({**dict(gift), "raised_amount": confirmed["total"], "contributor_count": confirmed["people"]})
        gifts = enriched
    return render_template("index.html", gifts=gifts, categories=CATEGORIES,
                           selected_category=category, query=query)

@app.post("/book/<int:gift_id>")
def book(gift_id):
    name = request.form.get("person_name", "").strip()
    note = request.form.get("note", "").strip()
    if not name:
        flash("Вкажіть, будь ласка, своє ім’я.", "error")
        return redirect(url_for("index"))
    with db() as con:
        gift = con.execute("SELECT id FROM gifts WHERE id=?", (gift_id,)).fetchone()
        if not gift:
            abort(404)
        try:
            con.execute("INSERT INTO bookings (gift_id, person_name, note) VALUES (?, ?, ?)",
                        (gift_id, name, note))
            flash("Подарунок успішно заброньовано!", "success")
        except sqlite3.IntegrityError:
            flash("Цей подарунок уже заброньований.", "error")
    return redirect(url_for("index"))

@app.post("/contribute/<int:gift_id>")
def contribute(gift_id):
    name = request.form.get("person_name", "").strip()
    raw_amount = request.form.get("amount", "").strip().replace(",", ".")
    try:
        amount = float(raw_amount)
    except ValueError:
        amount = 0
    if not name or amount <= 0:
        flash("Вкажіть ім’я та суму внеску більше нуля.", "error")
        return redirect(url_for("index"))
    with db() as con:
        gift = con.execute("SELECT title FROM gifts WHERE id=?", (gift_id,)).fetchone()
        if not gift:
            abort(404)
        cur = con.execute(
            "INSERT INTO contributions (gift_id, person_name, amount, confirmed) VALUES (?, ?, ?, 0)",
            (gift_id, name, amount)
        )
        contribution_id = cur.lastrowid
    return redirect(url_for("payment_instructions", contribution_id=contribution_id))


@app.route("/payment/<int:contribution_id>")
def payment_instructions(contribution_id):
    with db() as con:
        contribution = con.execute(
            """SELECT contributions.*, gifts.title AS gift_title
               FROM contributions JOIN gifts ON gifts.id=contributions.gift_id
               WHERE contributions.id=?""",
            (contribution_id,)
        ).fetchone()
    if not contribution:
        abort(404)
    return render_template("payment.html", contribution=contribution, card_number=CARD_NUMBER)


@app.post("/suggest")
def suggest():
    title = request.form.get("title", "").strip()
    person = request.form.get("person_name", "").strip()
    link = request.form.get("link", "").strip()
    note = request.form.get("note", "").strip()
    if not title or not person:
        flash("Вкажіть назву подарунка та своє ім’я.", "error")
        return redirect(url_for("index"))
    with db() as con:
        con.execute("INSERT INTO suggestions (title, person_name, link, note) VALUES (?, ?, ?, ?)",
                    (title, person, link, note))
    flash("Ідею подарунка надіслано власнику Wishlist!", "success")
    return redirect(url_for("index"))

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if request.form.get("password", "") == ADMIN_PASSWORD:
            session["admin"] = True
            return redirect(url_for("admin"))
        flash("Неправильний пароль.", "error")
    return render_template("admin_login.html")

@app.post("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("index"))

@app.route("/admin")
@admin_required
def admin():
    with db() as con:
        gifts = con.execute("""
            SELECT gifts.*, bookings.person_name AS booked_by, bookings.note AS booking_note
            FROM gifts LEFT JOIN bookings ON bookings.gift_id = gifts.id
            ORDER BY gifts.created_at DESC
        """).fetchall()
        suggestions = con.execute("SELECT * FROM suggestions ORDER BY created_at DESC").fetchall()
        contributions = con.execute(
            """SELECT contributions.*, gifts.title AS gift_title
               FROM contributions JOIN gifts ON gifts.id=contributions.gift_id
               ORDER BY contributions.created_at DESC"""
        ).fetchall()
    return render_template("admin.html", gifts=gifts, suggestions=suggestions,
                           contributions=contributions, categories=CATEGORIES)

@app.post("/admin/gift")
@admin_required
def add_gift():
    title = request.form.get("title", "").strip()
    if not title:
        flash("Назва подарунка обов’язкова.", "error")
        return redirect(url_for("admin"))
    with db() as con:
        con.execute("""INSERT INTO gifts
                       (title, description, category, price, image_url, shop_url, target_amount, jar_url)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (title, request.form.get("description", "").strip(),
                     request.form.get("category", "Інше"),
                     request.form.get("price", "").strip(),
                     request.form.get("image_url", "").strip(),
                     request.form.get("shop_url", "").strip(),
                     float(request.form.get("target_amount", "0") or 0),
                     request.form.get("jar_url", "").strip()))
    flash("Подарунок додано.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/gift/<int:gift_id>/update")
@admin_required
def update_gift(gift_id):
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    image_url = request.form.get("image_url", "").strip()

    try:
        target_amount = float(request.form.get("target_amount", "0") or 0)
    except ValueError:
        target_amount = 0

    if not title or target_amount < 0:
        flash("Перевір назву подарунка та ціль збору.", "error")
        return redirect(url_for("admin"))

    with db() as con:
        con.execute(
            """UPDATE gifts
               SET title=?, description=?, image_url=?,
                   target_amount=?, price=?, shop_url=?
               WHERE id=?""",
            (
                title,
                description,
                image_url,
                target_amount,
                request.form.get("price", "").strip(),
                request.form.get("shop_url", "").strip(),
                gift_id
            )
        )

    flash("Подарунок успішно оновлено.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/gift/<int:gift_id>/delete")
@admin_required
def delete_gift(gift_id):
    with db() as con:
        con.execute(
            "DELETE FROM bookings WHERE gift_id=?",
            (gift_id,)
        )
        con.execute(
            "DELETE FROM contributions WHERE gift_id=?",
            (gift_id,)
        )
        con.execute(
            "DELETE FROM gifts WHERE id=?",
            (gift_id,)
        )

    flash("Подарунок видалено.", "success")
    return redirect(url_for("admin"))

@app.post("/admin/booking/<int:gift_id>/cancel")
@admin_required
def cancel_booking(gift_id):
    with db() as con:
        con.execute("DELETE FROM bookings WHERE gift_id=?", (gift_id,))
    flash("Бронювання скасовано.", "success")
    return redirect(url_for("admin"))

@app.post("/admin/contribution/<int:contribution_id>/confirm")
@admin_required
def confirm_contribution(contribution_id):
    with db() as con:
        con.execute("UPDATE contributions SET confirmed=1 WHERE id=?", (contribution_id,))
    flash("Внесок підтверджено та додано до прогресу збору.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/contribution/<int:contribution_id>/delete")
@admin_required
def delete_contribution(contribution_id):
    with db() as con:
        con.execute("DELETE FROM contributions WHERE id=?", (contribution_id,))
    flash("Запис про внесок видалено.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/suggestion/<int:suggestion_id>/delete")
@admin_required
def delete_suggestion(suggestion_id):
    with db() as con:
        con.execute("DELETE FROM suggestions WHERE id=?", (suggestion_id,))
    flash("Пропозицію видалено.", "success")
    return redirect(url_for("admin"))

@app.route("/card/<int:gift_id>")
def card_transfer(gift_id):
    with db() as con:
        gift = con.execute(
            "SELECT title FROM gifts WHERE id=?",
            (gift_id,)
        ).fetchone()

    if not gift:
        abort(404)

    return render_template(
        "card_transfer.html",
        gift=gift,
        card_number=CARD_NUMBER
    )


@app.route("/admin/import-database", methods=["GET", "POST"])
@admin_required
def import_database():
    if request.method == "POST":
        uploaded = request.files.get("database")

        if not uploaded or not uploaded.filename:
            flash("Вибери файл wishlist.db.", "error")
            return redirect(url_for("import_database"))

        import tempfile

        temp_path = DB_PATH + ".upload"
        backup_path = DB_PATH + ".before_import"

        try:
            uploaded.save(temp_path)

            check = sqlite3.connect(temp_path)
            result = check.execute("PRAGMA integrity_check").fetchone()[0]
            gifts_count = check.execute(
                "SELECT COUNT(*) FROM gifts"
            ).fetchone()[0]
            check.close()

            if result != "ok" or gifts_count == 0:
                os.remove(temp_path)
                flash("Файл бази даних не пройшов перевірку.", "error")
                return redirect(url_for("import_database"))

            if os.path.exists(DB_PATH):
                import shutil
                shutil.copy2(DB_PATH, backup_path)

            os.replace(temp_path, DB_PATH)

            flash(f"Базу успішно імпортовано. Подарунків: {gifts_count}.", "success")
            return redirect(url_for("admin"))

        except Exception:
            if os.path.exists(temp_path):
                os.remove(temp_path)
            app.logger.exception("Database import failed")
            flash("Не вдалося імпортувати базу даних.", "error")
            return redirect(url_for("import_database"))

    return render_template("import_database.html")


init_db()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5002, debug=True)