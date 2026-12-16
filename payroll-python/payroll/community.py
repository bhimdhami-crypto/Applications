"""Community and chat. The community page carries HR's announcements (with likes and comments), this month's
birthdays and work anniversaries, and new starters. Chat is one-to-one messages between staff of the company."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for

from .auth import login_required
from .db import all_, audit, get_db, one

bp = Blueprint("community", __name__)

NAME = "TRIM(e.first_name || ' ' || e.surname)"
KINDS = ["News", "Event", "Notice", "Welcome"]


def _admin() -> bool:
    return "community_admin" in g.perms


def _who() -> tuple[str, str]:
    """(identity, display name) of the signed-in user: the staff number, or the user code for an admin login."""
    me = g.get("me")
    if me:
        return me["emp_no"], f"{me['first_name']} {me['surname']}".title()
    return f"user:{g.user['code']}", session.get("user_name") or g.user["code"]


def celebrations(today: date | None = None) -> dict:
    today = today or date.today()
    mm = f"{today.month:02d}"
    births = all_(f"SELECT e.emp_no, {NAME} name, e.designation, e.date_of_birth d FROM employees e WHERE e.terminated = 0 "
                  f"AND substr(e.date_of_birth, 6, 2) = ? AND e.date_of_birth GLOB '[0-9][0-9][0-9][0-9]-*' "
                  f"ORDER BY substr(e.date_of_birth, 9, 2)", (mm,))
    years = all_(f"SELECT e.emp_no, {NAME} name, e.designation, e.employment_date d FROM employees e WHERE e.terminated = 0 "
                 f"AND substr(e.employment_date, 6, 2) = ? AND e.employment_date GLOB '[0-9][0-9][0-9][0-9]-*' "
                 f"AND substr(e.employment_date, 1, 4) < ? ORDER BY substr(e.employment_date, 9, 2)",
                 (mm, str(today.year)))
    new = all_(f"SELECT e.emp_no, {NAME} name, e.designation, e.employment_date d FROM employees e WHERE e.terminated = 0 "
               f"AND e.employment_date GLOB '[0-9][0-9][0-9][0-9]-*' AND e.employment_date BETWEEN ? AND ? "
               f"ORDER BY e.employment_date DESC", ((today - timedelta(days=60)).isoformat(), today.isoformat()))
    return {"births": [dict(r, day=int(r["d"][8:10])) for r in births],
            "years": [dict(r, day=int(r["d"][8:10]), n=today.year - int(r["d"][:4])) for r in years],
            "new": new, "today": today}


# ------------------------------------------------------------------ community
@bp.route("/community", methods=["GET", "POST"])
@login_required
def index():
    db = get_db()
    who, who_name = _who()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "post":
            if not _admin():
                abort(403)
            body = (request.form.get("body") or "").strip()
            if not body:
                flash("Write the announcement.", "error")
            else:
                kind = request.form.get("kind") if request.form.get("kind") in KINDS else "News"
                db.execute("INSERT INTO posts (title, body, kind, pinned, event_on, author, author_no) VALUES (?,?,?,?,?,?,?)",
                           ((request.form.get("title") or "").strip() or None, body, kind,
                            1 if request.form.get("pinned") else 0, request.form.get("event_on") or None, who_name,
                            who if not who.startswith("user:") else None))
                audit("Post announcement", (request.form.get("title") or body)[:80])
        elif action == "like":
            pid = request.form.get("id", type=int)
            if one("SELECT 1 FROM post_likes WHERE post_id = ? AND who = ?", (pid, who)):
                db.execute("DELETE FROM post_likes WHERE post_id = ? AND who = ?", (pid, who))
            elif one("SELECT 1 FROM posts WHERE id = ?", (pid,)):
                db.execute("INSERT INTO post_likes VALUES (?, ?)", (pid, who))
        elif action == "comment":
            pid = request.form.get("id", type=int)
            body = (request.form.get("body") or "").strip()
            if body and one("SELECT 1 FROM posts WHERE id = ?", (pid,)):
                db.execute("INSERT INTO post_comments (post_id, who, who_name, body) VALUES (?,?,?,?)",
                           (pid, who, who_name, body[:2000]))
        elif action == "delete_comment":
            c = one("SELECT * FROM post_comments WHERE id = ?", (request.form.get("id", type=int),))
            if c and (c["who"] == who or _admin()):
                db.execute("DELETE FROM post_comments WHERE id = ?", (c["id"],))
        elif action in ("delete_post", "pin"):
            if not _admin():
                abort(403)
            pid = request.form.get("id", type=int)
            if action == "pin":
                db.execute("UPDATE posts SET pinned = 1 - pinned WHERE id = ?", (pid,))
            else:
                db.execute("DELETE FROM posts WHERE id = ?", (pid,))
                audit("Delete announcement", str(pid))
        db.commit()
        return redirect(url_for("community.index") + (f"#p{request.form.get('id')}" if request.form.get("id") else ""))
    posts = [dict(p) for p in all_(
        "SELECT p.*, (SELECT COUNT(*) FROM post_likes l WHERE l.post_id = p.id) likes, "
        "EXISTS (SELECT 1 FROM post_likes l WHERE l.post_id = p.id AND l.who = ?) liked FROM posts p "
        "ORDER BY p.pinned DESC, p.created_at DESC, p.id DESC LIMIT 50", (who,))]
    comments: dict[int, list] = {}
    if posts:
        ids = [p["id"] for p in posts]
        for c in all_(f"SELECT * FROM post_comments WHERE post_id IN ({','.join('?' * len(ids))}) ORDER BY id", ids):
            comments.setdefault(c["post_id"], []).append(c)
    events = all_("SELECT * FROM posts WHERE kind = 'Event' AND event_on >= ? ORDER BY event_on LIMIT 5",
                  (date.today().isoformat(),))
    return render_template("community/index.html", posts=posts, comments=comments, who=who, admin=_admin(),
                           kinds=KINDS, c=celebrations(), events=events)


# ------------------------------------------------------------------ chat
def unread_messages(emp_no: str) -> int:
    return one("SELECT COUNT(*) n FROM messages WHERE recipient = ? AND read_at IS NULL", (emp_no,))["n"]


def _conversations(me_no: str):
    rows = all_(f"""SELECT other, MAX(id) last_id, SUM(CASE WHEN recipient = ? AND read_at IS NULL THEN 1 ELSE 0 END) unread
                    FROM (SELECT id, recipient, read_at, CASE WHEN sender = ? THEN recipient ELSE sender END other
                          FROM messages WHERE sender = ? OR recipient = ?) GROUP BY other ORDER BY last_id DESC""",
                (me_no, me_no, me_no, me_no))
    out = []
    for r in rows:
        e = one(f"SELECT e.emp_no, {NAME} name, e.designation FROM employees e WHERE e.emp_no = ?", (r["other"],))
        last = one("SELECT * FROM messages WHERE id = ?", (r["last_id"],))
        if e:
            out.append({"e": e, "last": last, "unread": r["unread"]})
    return out


@bp.route("/chat", methods=["GET", "POST"])
@bp.route("/chat/<emp_no>", methods=["GET", "POST"])
@login_required
def chat(emp_no=None):
    me = g.get("me")
    if not me:
        abort(403, "Chat is for logins linked to a staff record in this company.")
    db = get_db()
    other = None
    if emp_no:
        other = one(f"SELECT e.emp_no, {NAME} name, e.designation, e.terminated FROM employees e WHERE e.emp_no = ?",
                    (emp_no,))
        if not other or other["emp_no"] == me["emp_no"]:
            abort(404)
    if request.method == "POST":
        body = (request.form.get("body") or "").strip()
        if other and body and not other["terminated"]:
            db.execute("INSERT INTO messages (sender, recipient, body) VALUES (?,?,?)",
                       (me["emp_no"], other["emp_no"], body[:4000]))
            db.commit()
        return redirect(url_for("community.chat", emp_no=emp_no) + "#end")
    thread = []
    if other:
        db.execute("UPDATE messages SET read_at = ? WHERE recipient = ? AND sender = ? AND read_at IS NULL",
                   (datetime.now().strftime("%Y-%m-%d %H:%M"), me["emp_no"], other["emp_no"]))
        db.commit()
        thread = all_("SELECT * FROM messages WHERE (sender = ? AND recipient = ?) OR (sender = ? AND recipient = ?) "
                      "ORDER BY id DESC LIMIT 200", (me["emp_no"], other["emp_no"], other["emp_no"], me["emp_no"]))[::-1]
    people = all_(f"SELECT e.emp_no, {NAME} name, e.designation FROM employees e WHERE e.terminated = 0 "
                  f"AND e.emp_no <> ? ORDER BY e.first_name, e.surname", (me["emp_no"],))
    return render_template("community/chat.html", convs=_conversations(me["emp_no"]), other=other, thread=thread,
                           me=me, people=people, last_id=thread[-1]["id"] if thread else 0)


@bp.route("/chat/<emp_no>/since/<int:last_id>")
@login_required
def chat_since(emp_no, last_id):
    """New messages in a conversation, for the open chat page to fetch every few seconds."""
    me = g.get("me")
    if not me:
        abort(403)
    rows = all_("SELECT * FROM messages WHERE id > ? AND ((sender = ? AND recipient = ?) OR (sender = ? AND recipient = ?)) "
                "ORDER BY id", (last_id, me["emp_no"], emp_no, emp_no, me["emp_no"]))
    if rows:
        get_db().execute("UPDATE messages SET read_at = ? WHERE recipient = ? AND sender = ? AND read_at IS NULL",
                         (datetime.now().strftime("%Y-%m-%d %H:%M"), me["emp_no"], emp_no))
        get_db().commit()
    return jsonify([{"id": r["id"], "mine": r["sender"] == me["emp_no"], "body": r["body"], "at": r["sent_at"][11:16]}
                    for r in rows])
