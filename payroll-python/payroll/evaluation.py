"""Evaluation: HR opens a review cycle; each staff member sets goals and rates themself; their manager (or HR)
rates them, recommends and plans their development; the staff member acknowledges the result."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, session, url_for

from .auth import login_required, requires
from .db import all_, audit, get_db, one

bp = Blueprint("evaluation", __name__, url_prefix="/evaluation")

NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"
SCALE = [(5, "Outstanding"), (4, "Exceeds expectations"), (3, "Meets expectations"), (2, "Needs improvement"),
         (1, "Unsatisfactory")]
DEFAULT_CRITERIA = [
    ("Quality of work", "Accurate, thorough and to the standard expected."),
    ("Productivity", "Gets the agreed volume of work done on time."),
    ("Job knowledge", "Knows the products, systems and procedures the job needs."),
    ("Customer focus", "Serves internal and external customers well."),
    ("Teamwork", "Works well with colleagues and shares knowledge."),
    ("Communication", "Clear and timely in speech and writing."),
    ("Initiative", "Solves problems and improves things without being asked."),
    ("Attendance and punctuality", "Reliable, on time, follows policies."),
]
RECOMMENDATIONS = ["No change", "Confirm in post", "Salary increment", "Promotion", "Training",
                   "Performance improvement plan", "Extend probation", "Renew contract", "Do not renew contract"]
STATUS = {"SELF_REVIEW": "Self review", "MANAGER_REVIEW": "Manager review", "COMPLETED": "Completed"}


def rating_for(score) -> str | None:
    if score is None:
        return None
    for floor, label in ((4.5, "Outstanding"), (3.5, "Exceeds expectations"), (2.5, "Meets expectations"),
                         (1.5, "Needs improvement")):
        if score >= floor:
            return label
    return "Unsatisfactory"


@bp.app_template_filter("review_status")
def review_status(code):
    return STATUS.get(code, code)


def _is_admin() -> bool:
    return "evaluation_admin" in g.perms


def _who() -> str:
    me = g.get("me")
    if me:
        return f"{me['first_name']} {me['surname']}".title()
    return session.get("user_name") or ""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _review(rid: int):
    r = one(f"SELECT r.*, c.name cycle_name, c.status cycle_status, c.period_start, c.period_end, c.self_due, "
            f"c.manager_due, c.goals_weight, {NAME} name, e.designation, e.division, e.employment_date, "
            f"m.first_name || ' ' || m.surname reviewer_name FROM reviews r JOIN review_cycles c ON c.id = r.cycle_id "
            f"JOIN employees e ON e.emp_no = r.emp_no LEFT JOIN employees m ON m.emp_no = r.reviewer_no "
            f"WHERE r.id = ?", (rid,))
    if not r:
        abort(404)
    return r


def _role(r) -> dict:
    """What the signed-in user may do with this review."""
    me = g.get("me")
    mine = bool(me and me["emp_no"] == r["emp_no"])
    reviewer = bool(me and me["emp_no"] == r["reviewer_no"]) and not mine
    admin = _is_admin() and not mine
    open_ = r["cycle_status"] == "OPEN"
    return {"mine": mine, "reviewer": reviewer, "admin": admin,
            "see": mine or reviewer or admin,
            "self_edit": open_ and mine and r["status"] == "SELF_REVIEW",
            "goals_edit": open_ and r["status"] != "COMPLETED" and (mine and r["status"] == "SELF_REVIEW" or reviewer or admin),
            "manager_edit": open_ and r["status"] == "MANAGER_REVIEW" and (reviewer or admin),
            "skip_self": open_ and r["status"] == "SELF_REVIEW" and (reviewer or admin),
            "ack": mine and r["status"] == "COMPLETED" and not r["ack_at"],
            "hr_note": _is_admin() and not mine}


def _score(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return v if 1 <= v <= 5 else None


def _weighted(pairs) -> float | None:
    """Weighted average of (score, weight) pairs with a score."""
    pairs = [(s, w if w and w > 0 else 1) for s, w in pairs if s]
    total = sum(w for _, w in pairs)
    return round(sum(s * w for s, w in pairs) / total, 2) if total else None


def compute(rid: int):
    """Work out the competency, goals and final scores from the manager's ratings."""
    db = get_db()
    r = _review(rid)
    comp = _weighted([(x["manager_score"], x["weight"]) for x in all_(
        "SELECT s.manager_score, c.weight FROM review_criteria c LEFT JOIN review_scores s ON s.criterion_id = c.id "
        "AND s.review_id = ? WHERE c.cycle_id = ?", (rid, r["cycle_id"]))])
    gl = _weighted([(x["manager_score"], x["weight"]) for x in all_(
        "SELECT manager_score, weight FROM goals WHERE review_id = ?", (rid,))])
    if comp is not None and gl is not None:
        gw = (r["goals_weight"] or 0) / 100
        final = round(gl * gw + comp * (1 - gw), 2)
    else:
        final = comp if gl is None else gl
    db.execute("UPDATE reviews SET competency_score = ?, goals_score = ?, final_score = ?, rating = ? WHERE id = ?",
               (comp, gl, final, rating_for(final), rid))


def _add_reviews(cycle_id: int) -> int:
    """A review for every active staff member not in the cycle yet, with their manager as reviewer."""
    db = get_db()
    n = 0
    for e in all_("SELECT emp_no, manager_no FROM employees WHERE terminated = 0"):
        n += db.execute("INSERT OR IGNORE INTO reviews (cycle_id, emp_no, reviewer_no) VALUES (?,?,?)",
                        (cycle_id, e["emp_no"], e["manager_no"])).rowcount
    return n


# ------------------------------------------------------------------ staff
@bp.route("/")
@login_required
def mine():
    me = g.get("me")
    if not me:
        if _is_admin():
            return redirect(url_for("evaluation.cycles"))
        abort(403, "This login is not linked to a staff record in this company.")
    rows = all_("SELECT r.*, c.name cycle_name, c.status cycle_status, c.self_due, c.period_start, c.period_end "
                "FROM reviews r JOIN review_cycles c ON c.id = r.cycle_id WHERE r.emp_no = ? "
                "ORDER BY c.period_end DESC", (me["emp_no"],))
    current = next((r for r in rows if r["cycle_status"] == "OPEN"), None)
    if current and request.args.get("list") is None:
        return redirect(url_for("evaluation.review", rid=current["id"]))
    return render_template("evaluation/mine.html", rows=rows)


@bp.route("/team")
@login_required
def team():
    me = g.get("me")
    if not me and not _is_admin():
        abort(403)
    rows = all_(f"SELECT r.*, c.name cycle_name, c.manager_due, {NAME} name, e.designation FROM reviews r "
                f"JOIN review_cycles c ON c.id = r.cycle_id JOIN employees e ON e.emp_no = r.emp_no "
                f"WHERE c.status = 'OPEN' AND r.reviewer_no = ? AND r.emp_no <> ? "
                f"ORDER BY CASE r.status WHEN 'MANAGER_REVIEW' THEN 0 WHEN 'SELF_REVIEW' THEN 1 ELSE 2 END, e.first_name",
                (me["emp_no"] if me else "", me["emp_no"] if me else ""))
    return render_template("evaluation/team.html", rows=rows)


@bp.route("/review/<int:rid>", methods=["GET", "POST"])
@login_required
def review(rid):
    r = _review(rid)
    role = _role(r)
    if not role["see"]:
        abort(403)
    db = get_db()
    criteria = all_("SELECT c.*, s.self_score, s.manager_score, s.self_note, s.manager_note FROM review_criteria c "
                    "LEFT JOIN review_scores s ON s.criterion_id = c.id AND s.review_id = ? WHERE c.cycle_id = ? "
                    "ORDER BY c.sort, c.id", (rid, r["cycle_id"]))
    goals = all_("SELECT * FROM goals WHERE review_id = ? ORDER BY id", (rid,))
    if request.method == "POST":
        action = request.form.get("action", "")
        f = request.form
        if action == "add_goal" and role["goals_edit"]:
            title = (f.get("title") or "").strip()
            if not title:
                flash("Enter the goal.", "error")
            else:
                db.execute("INSERT INTO goals (review_id, title, measure, weight, due_on, created_by) VALUES (?,?,?,?,?,?)",
                           (rid, title, (f.get("measure") or "").strip() or None, f.get("weight", type=float) or 0,
                            f.get("due_on") or None, _who()))
                audit("Add goal", title, emp_no=r["emp_no"])
        elif action == "delete_goal" and role["goals_edit"]:
            db.execute("DELETE FROM goals WHERE id = ? AND review_id = ?", (f.get("goal_id", type=int), rid))
        elif action in ("save_self", "submit_self") and role["self_edit"]:
            for c in criteria:
                db.execute("INSERT INTO review_scores (review_id, criterion_id, self_score, self_note) VALUES (?,?,?,?) "
                           "ON CONFLICT (review_id, criterion_id) DO UPDATE SET self_score = excluded.self_score, "
                           "self_note = excluded.self_note",
                           (rid, c["id"], _score(f.get(f"c{c['id']}")), (f.get(f"cn{c['id']}") or "").strip() or None))
            for gl in goals:
                db.execute("UPDATE goals SET self_score = ?, progress = ?, self_note = ? WHERE id = ?",
                           (_score(f.get(f"g{gl['id']}")), max(0, min(100, f.get(f"gp{gl['id']}", type=int) or 0)),
                            (f.get(f"gn{gl['id']}") or "").strip() or None, gl["id"]))
            db.execute("UPDATE reviews SET self_comments = ? WHERE id = ?", ((f.get("self_comments") or "").strip() or None, rid))
            if action == "submit_self":
                missing = [c["title"] for c in criteria if not _score(f.get(f"c{c['id']}"))] + \
                          [gl["title"] for gl in goals if not _score(f.get(f"g{gl['id']}"))]
                total_w = sum(gl["weight"] or 0 for gl in goals)
                if missing:
                    flash("Rate everything before sending: " + ", ".join(missing[:4]) + ("…" if len(missing) > 4 else ""), "error")
                elif goals and abs(total_w - 100) > 0.01:
                    flash(f"Goal weights add up to {total_w:g}%; make them 100%.", "error")
                else:
                    db.execute("UPDATE reviews SET status = 'MANAGER_REVIEW', self_submitted_at = ? WHERE id = ?",
                               (_now(), rid))
                    audit("Send self review", r["cycle_name"], emp_no=r["emp_no"])
                    flash("Your self review is sent to " + ("your manager." if r["reviewer_no"] else "HR."), "ok")
            else:
                flash("Saved. Send it when you are ready.", "ok")
        elif action == "skip_self" and role["skip_self"]:
            db.execute("UPDATE reviews SET status = 'MANAGER_REVIEW', self_skipped_by = ? WHERE id = ?", (_who(), rid))
            audit("Skip self review", r["cycle_name"], emp_no=r["emp_no"])
            flash("Self review skipped: you can now rate.", "ok")
        elif action in ("save_manager", "submit_manager") and role["manager_edit"]:
            for c in criteria:
                db.execute("INSERT INTO review_scores (review_id, criterion_id, manager_score, manager_note) VALUES (?,?,?,?) "
                           "ON CONFLICT (review_id, criterion_id) DO UPDATE SET manager_score = excluded.manager_score, "
                           "manager_note = excluded.manager_note",
                           (rid, c["id"], _score(f.get(f"m{c['id']}")), (f.get(f"mn{c['id']}") or "").strip() or None))
            for gl in goals:
                db.execute("UPDATE goals SET manager_score = ?, manager_note = ? WHERE id = ?",
                           (_score(f.get(f"mg{gl['id']}")), (f.get(f"mgn{gl['id']}") or "").strip() or None, gl["id"]))
            db.execute("UPDATE reviews SET strengths = ?, improvements = ?, development_plan = ?, recommendation = ?, "
                       "manager_comments = ? WHERE id = ?",
                       [(f.get(k) or "").strip() or None for k in ("strengths", "improvements", "development_plan",
                                                                   "recommendation", "manager_comments")] + [rid])
            compute(rid)
            if action == "submit_manager":
                missing = [c["title"] for c in criteria if not _score(f.get(f"m{c['id']}"))] + \
                          [gl["title"] for gl in goals if not _score(f.get(f"mg{gl['id']}"))]
                if missing:
                    flash("Rate everything before completing: " + ", ".join(missing[:4]) + ("…" if len(missing) > 4 else ""), "error")
                else:
                    db.execute("UPDATE reviews SET status = 'COMPLETED', manager_by = ?, completed_at = ? WHERE id = ?",
                               (_who(), _now(), rid))
                    audit("Complete review", r["cycle_name"], emp_no=r["emp_no"])
                    flash("Review completed. The staff member can now read and acknowledge it.", "ok")
            else:
                flash("Saved.", "ok")
        elif action == "ack" and role["ack"]:
            db.execute("UPDATE reviews SET ack_at = ?, ack_comments = ? WHERE id = ?",
                       (_now(), (f.get("ack_comments") or "").strip() or None, rid))
            audit("Acknowledge review", r["cycle_name"], emp_no=r["emp_no"])
            flash("Thank you: your acknowledgement is recorded.", "ok")
        elif action == "hr_note" and role["hr_note"]:
            db.execute("UPDATE reviews SET hr_comments = ? WHERE id = ?", ((f.get("hr_comments") or "").strip() or None, rid))
        elif action == "reopen" and _is_admin() and r["cycle_status"] == "OPEN" and r["status"] == "COMPLETED":
            db.execute("UPDATE reviews SET status = 'MANAGER_REVIEW', completed_at = NULL, ack_at = NULL WHERE id = ?", (rid,))
            audit("Reopen review", r["cycle_name"], emp_no=r["emp_no"])
        else:
            abort(403)
        db.commit()
        return redirect(url_for("evaluation.review", rid=rid))
    return render_template("evaluation/review.html", r=r, role=role, criteria=criteria, goals=goals, scale=SCALE,
                           recommendations=RECOMMENDATIONS, goal_total=sum(gl["weight"] or 0 for gl in goals))


# ------------------------------------------------------------------ HR: cycles
@bp.route("/cycles", methods=["GET", "POST"])
@requires("evaluation_admin")
def cycles():
    db = get_db()
    if request.method == "POST":
        f = request.form
        name = (f.get("name") or "").strip()
        start, end = f.get("period_start") or "", f.get("period_end") or ""
        if not name or not start or not end or end <= start:
            flash("Enter a name and a review period that ends after it starts.", "error")
            return redirect(url_for("evaluation.cycles"))
        cur = db.execute("INSERT INTO review_cycles (name, period_start, period_end, self_due, manager_due, goals_weight, "
                         "created_by) VALUES (?,?,?,?,?,?,?)",
                         (name, start, end, f.get("self_due") or None, f.get("manager_due") or None,
                          max(0, min(100, f.get("goals_weight", type=float) or 0)), _who()))
        cid = cur.lastrowid
        for i, (t, d) in enumerate(DEFAULT_CRITERIA):
            db.execute("INSERT INTO review_criteria (cycle_id, title, description, weight, sort) VALUES (?,?,?,1,?)",
                       (cid, t, d, i))
        n = _add_reviews(cid)
        audit("Open review cycle", f"{name}: {n} staff")
        db.commit()
        flash(f"Opened {name} for {n} staff. Check the competencies below before staff start.", "ok")
        return redirect(url_for("evaluation.cycle", cid=cid))
    rows = all_("SELECT c.*, COUNT(r.id) n, SUM(r.status = 'COMPLETED') done, SUM(r.status = 'MANAGER_REVIEW') mgr, "
                "AVG(r.final_score) avg FROM review_cycles c LEFT JOIN reviews r ON r.cycle_id = c.id "
                "GROUP BY c.id ORDER BY c.status DESC, c.period_end DESC")
    y = date.today().year
    return render_template("evaluation/cycles.html", rows=rows, year=y)


@bp.route("/cycles/<int:cid>", methods=["GET", "POST"])
@requires("evaluation_admin")
def cycle(cid):
    db = get_db()
    c = one("SELECT * FROM review_cycles WHERE id = ?", (cid,))
    if not c:
        abort(404)
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "add_criterion" and (f.get("title") or "").strip():
            db.execute("INSERT INTO review_criteria (cycle_id, title, description, weight, sort) VALUES (?,?,?,?,?)",
                       (cid, f["title"].strip(), (f.get("description") or "").strip() or None,
                        f.get("weight", type=float) or 1, 99))
        elif action == "delete_criterion":
            db.execute("DELETE FROM review_criteria WHERE id = ? AND cycle_id = ?", (f.get("id", type=int), cid))
        elif action == "weights":
            for cr in all_("SELECT id FROM review_criteria WHERE cycle_id = ?", (cid,)):
                w = f.get(f"w{cr['id']}", type=float)
                if w is not None and w > 0:
                    db.execute("UPDATE review_criteria SET weight = ? WHERE id = ?", (w, cr["id"]))
            db.execute("UPDATE review_cycles SET self_due = ?, manager_due = ?, goals_weight = ? WHERE id = ?",
                       (f.get("self_due") or None, f.get("manager_due") or None,
                        max(0, min(100, f.get("goals_weight", type=float) or 0)), cid))
            flash("Saved.", "ok")
        elif action == "sync":
            n = _add_reviews(cid)
            m = db.execute("UPDATE reviews SET reviewer_no = (SELECT manager_no FROM employees e WHERE e.emp_no = reviews.emp_no) "
                           "WHERE cycle_id = ? AND status <> 'COMPLETED'", (cid,)).rowcount
            flash(f"Added {n} new staff; reviewers of {m} open reviews follow the reporting lines now.", "ok")
        elif action == "remove_review":
            db.execute("DELETE FROM reviews WHERE id = ? AND cycle_id = ? AND status = 'SELF_REVIEW'", (f.get("id", type=int), cid))
        elif action == "close":
            db.execute("UPDATE review_cycles SET status = 'CLOSED', closed_at = ? WHERE id = ?", (_now(), cid))
            audit("Close review cycle", c["name"])
            flash("Closed. Reviews are now read-only.", "ok")
        elif action == "reopen":
            db.execute("UPDATE review_cycles SET status = 'OPEN', closed_at = NULL WHERE id = ?", (cid,))
            audit("Reopen review cycle", c["name"])
        db.commit()
        return redirect(url_for("evaluation.cycle", cid=cid, **({"status": request.args["status"]} if request.args.get("status") else {})))
    status = request.args.get("status", "")
    sql = (f"SELECT r.*, {NAME} name, e.designation, e.division, m.first_name || ' ' || m.surname reviewer_name "
           f"FROM reviews r JOIN employees e ON e.emp_no = r.emp_no LEFT JOIN employees m ON m.emp_no = r.reviewer_no "
           f"WHERE r.cycle_id = ?")
    args: list = [cid]
    if status:
        sql += " AND r.status = ?"
        args.append(status)
    rows = all_(sql + " ORDER BY e.first_name", args)
    if request.args.get("format") == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["Staff no", "Name", "Designation", "Division", "Reviewer", "Status", "Competencies", "Goals",
                    "Final score", "Rating", "Recommendation", "Acknowledged"])
        for r in rows:
            w.writerow([r["emp_no"], r["name"], r["designation"] or "", r["division"] or "", r["reviewer_name"] or "HR",
                        STATUS.get(r["status"]), r["competency_score"] or "", r["goals_score"] or "",
                        r["final_score"] or "", r["rating"] or "", r["recommendation"] or "", r["ack_at"] or ""])
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=review-{cid}.csv"})
    counts = {k: one("SELECT COUNT(*) n FROM reviews WHERE cycle_id = ? AND status = ?", (cid, k))["n"] for k in STATUS}
    dist = all_("SELECT rating, COUNT(*) n FROM reviews WHERE cycle_id = ? AND rating IS NOT NULL AND status = 'COMPLETED' "
                "GROUP BY rating", (cid,))
    criteria = all_("SELECT * FROM review_criteria WHERE cycle_id = ? ORDER BY sort, id", (cid,))
    return render_template("evaluation/cycle.html", c=c, rows=rows, counts=counts, criteria=criteria, status=status,
                           dist={d["rating"]: d["n"] for d in dist}, scale=SCALE)
