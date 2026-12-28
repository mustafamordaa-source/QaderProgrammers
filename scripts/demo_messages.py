"""A local TaskFlow with made-up people and messages, to look at the Messages page.

Start it with scripts/demo-messages.ps1, which builds the web app first. It
keeps everything in one temporary folder (its own database file, no real
email: what would be sent is printed here) and deletes that folder when it
stops. It never reads a .env file and talks to no server.
"""

from __future__ import annotations

import argparse
import logging
import mimetypes
import os
import shutil
import socket
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "demo-messages"


def work_dir(port: int) -> Path:
    """One folder for each port, so two demos never touch each other."""
    return Path(tempfile.gettempdir()) / f"taskflow-messages-demo-{port}"

# name, handle, roles
PEOPLE = [
    ("Nora Haddad", "nora", ["admin", "lead"]),
    ("Omar Farouk", "omar", ["member"]),
    ("Sara Lindqvist", "sara", ["member"]),
    ("Abdulrahman Abdulaziz Al-Mutairi Featherstonehaugh", "abdulrahman", ["member"]),
    ("هدى القحطاني", "huda", ["viewer"]),
]

RULE = """From today nobody pushes straight to `main`.

1. Work on a branch.
2. Open a pull request.
3. Wait for the checks, then merge.

**Why:** a direct push skipped the tests twice last week and took the site down for ten minutes."""

LONG = """Notes from the call about the exam import, so nobody has to ask twice.

## What we agreed

- The import runs at night, never during school hours.
- A file with more than 5,000 questions is split first.
- Each run writes a short report. The last one: `exam-import-2027-01-very-long-report-file-name-without-any-space-in-it.csv`

## Numbers from the test run

| Step | Minutes | Errors |
|---|---|---|
| Read the file | 4 | 0 |
| Check pictures | 21 | 3 |
| Save | 9 | 0 |

## Open points

1. Who looks at the three pictures that failed?
2. Do we keep the old report for 30 or 90 days?

> If something looks wrong, stop the import. It can start again from the last step."""


def prepare(port: int, work: Path) -> None:
    """Settings for the demo, before anything of the app is imported."""
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            sys.exit(f"Port {port} is in use. Is the demo running already? Pick another with -Port.")
    for old in work.glob("hub.db*"):
        old.unlink()
    work.mkdir(exist_ok=True)
    os.chdir(work)  # settings read .env from here, and there is none
    os.environ.update({
        "APP_ENV": "development",
        "SECRET_KEY": "only-for-the-local-demo-of-the-messages-page",
        "DATABASE_URL": f"sqlite:///{(work / 'hub.db').as_posix()}",
        "FILES_DIR": str(work / "files"),
        "HUB_BASE_URL": f"http://127.0.0.1:{port}",
        "SMTP_HOST": "demo.invalid", "SMTP_FROM": "hub@demo.invalid", "SMTP_USER": "", "SMTP_PASSWORD": "",
        "EMAIL_SENDER": "auto", "EMAIL_BATCH_SECONDS": "5", "EMAIL_POLL_SECONDS": "5",
        "CLAUDE_WATCH": "off", "CLAUDE_RELAY_SECRET": "", "CLAUDE_ALERT_TELEGRAM_TOKEN": "",
        "GITHUB_WEBHOOK_SECRET": "", "LOGS_GRAFANA_URL": "",
    })
    sys.path.insert(0, str(ROOT / "backend"))


def fake_mail(to: str, subject: str, body: str, html: str | None = None) -> None:
    print(f"  [not sent, demo] email to {to}: {subject}", flush=True)


def seed() -> None:
    """People, two tasks and the threads, through the real API so every rule applies."""
    from fastapi.testclient import TestClient

    from app import notify
    from app.database import SessionLocal
    from app.main import app
    from app.models import AccountType, Notification, Role, Task, User, utcnow
    from app.routers import messages
    from app.security import create_access_token, hash_password

    db = SessionLocal()
    users: dict[str, User] = {}
    for name, handle, roles in [*PEOPLE, ("Hub Helper", "hub-helper", ["member"])]:
        user = User(name=name, handle=handle, email=f"{handle}@demo.example", password_hash=hash_password(PASSWORD),
                    role=Role.programmer)
        user.set_roles(roles)
        if handle == "hub-helper":
            user.account_type = AccountType.bot
        db.add(user)
        users[handle] = user
    db.commit()

    client = TestClient(app)
    web = {h: {"Authorization": f"Bearer {create_access_token(u.id)}"} for h, u in users.items()}

    def post(path: str, headers: dict, body: dict) -> dict:
        r = client.post(path, headers=headers, json=body)
        if r.status_code >= 400:
            raise SystemExit(f"demo data: POST {path} answered {r.status_code}: {r.text}")
        return r.json()

    def token(path: str, who: str, agent: str) -> dict:
        scopes = ["tasks:read", "messages:read", "messages:write"]
        made = post(path, web[who], {"name": agent, "expires_days": 7, "scopes": scopes})
        return {"Authorization": f"Bearer {made['token']}", "X-Agent": agent}

    agent = token("/auth/tokens", "nora", "laptop-claude")
    bot = token(f"/users/{users['hub-helper'].id}/tokens", "nora", "helper-agent")

    banner = Task(title="Banner on the home page for the winter exams", created_by=users["nora"].id,
                  assignee_1_id=users["omar"].id)
    pay = Task(title="Change the bank account for refunds", created_by=users["nora"].id, restricted=True,
               assignee_1_id=users["omar"].id)
    db.add_all([banner, pay])
    db.commit()

    # The clock the messages code sees while the demo data is written.
    start, ago = utcnow(), timedelta()

    def clock():
        return start - ago

    messages.utcnow = notify.utcnow = clock

    def at(**when) -> None:
        nonlocal ago
        ago = timedelta(**when)

    def send(who, subject, body, to=(), **more) -> dict:
        headers = who if isinstance(who, dict) else web[who]
        return post("/messages", headers, {"to": list(to), "subject": subject, "body": body, **more})

    def reply(who, thread, body, **more) -> dict:
        headers = who if isinstance(who, dict) else web[who]
        return post(f"/messages/{thread['id']}/replies", headers, {"body": body, **more})

    def read(thread, *who) -> None:
        for h in who:
            post(f"/messages/{thread['id']}/read", web[h], {})

    at(days=6, hours=3)
    printer = send("omar", "May I order a second test phone?", "The old one no longer gets updates. About 600 SAR.",
                   ["nora"], needs_answer=True)
    at(days=6, hours=1)
    reply("nora", printer, "Yes. Send me the receipt.")
    at(days=6)
    read(printer, "omar")
    post(f"/messages/{printer['id']}/close", web["omar"], {})

    at(days=4)
    rule = send("nora", "New rule: no direct push to main", RULE, everybody=True)
    at(days=3, hours=20)
    read(rule, "sara", "huda")
    at(days=3, hours=2)
    read(rule, "omar")

    at(days=2, hours=5)
    notes = send("sara", "Exam import: what we agreed and what is open", LONG, ["omar", "abdulrahman"])
    at(days=2, hours=4)
    read(notes, "omar")
    reply("omar", notes, "I look at the three pictures today.")
    at(days=2, hours=1)
    reply("abdulrahman", notes, "90 days please. The school asked for an old report twice this year.")
    at(days=2)
    reply("sara", notes, "Good, 90 days then.")
    read(notes, "omar")

    at(days=1, hours=6)
    bank = send("nora", "Please do not touch this until Monday",
                "The bank changes the account on Sunday night. I write here when it is done.",
                ["omar", "sara"], task_id=pay.id)
    at(days=1, hours=5)
    read(bank, "sara", "omar")

    at(hours=9)
    helper = send("omar", "Which page shows the refund rules?", "I need the link for a parent.", ["hub-helper"],
                  needs_answer=True)
    at(hours=8, minutes=56)
    reply(bot, helper, "The rules are on the help page, under **Payments**, third question.")
    at(hours=8)
    read(helper, "omar")

    at(hours=5)
    lunch = send("omar", "Who can take the support phone on Thursday evening?",
                 "From 18:00 to 21:00. I am at my sister's wedding.", everybody=True, needs_answer=True)
    at(hours=4, minutes=30)
    read(lunch, "sara", "huda")
    reply("sara", lunch, "I can do it until 20:00.")
    at(hours=3, minutes=40)
    read(lunch, "nora")
    noise = reply("nora", lunch, "(a text that names a customer)")
    post(f"/messages/{lunch['id']}/texts/{noise['texts'][-1]['id']}/hide", web["nora"], {})
    at(hours=3, minutes=30)
    reply("nora", lunch, "I take 20:00 to 21:00.")

    at(hours=2, minutes=10)
    send("sara", "ملاحظات على نص الصفحة الرئيسية",
         "السلام عليكم عمر،\n\nراجعت النص العربي في الصفحة الرئيسية، وهذه ملاحظاتي:\n\n"
         "- العنوان طويل على الجوال، أقترح: «ابدأ اختبارك الآن»\n- كلمة **Dashboard** ما زالت بالإنجليزية\n"
         "- الأرقام في الجدول صحيحة\n\nخذ وقتك، لا شيء عاجل.", ["omar"])

    at(minutes=50)
    send("nora", "Can you show the banner on Thursday?",
         "The school wants to see it before the weekend. Is Thursday at 11:00 possible, or do you need more time?",
         ["omar", "sara"], needs_answer=True, task_id=banner.id)

    at(minutes=12)
    send(agent, "Your branch and the exam import change the same file",
         "Nora asked me to tell you: `import_exam.py` changed on both branches today. "
         "Do you want to merge first, or shall we?", ["omar"], needs_answer=True, asked_by_person=True)

    at()
    messages.utcnow = notify.utcnow = utcnow
    # Only what you do from now on shows as an email in this window.
    for row in db.query(Notification).filter_by(email_state="pending"):
        row.email_state = "skipped"
    db.commit()
    db.close()


def serve(port: int, web: Path) -> None:
    import uvicorn
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    from app.main import app

    # Windows may have another type for .js in its registry; a browser then refuses the script.
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    app.mount("/assets", StaticFiles(directory=web / "assets"))

    # The API comes first; every other address is a page of the web app.
    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> FileResponse:
        return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})

    print(f"""
  TaskFlow demo with made-up people. Open:

      http://127.0.0.1:{port}/team-messages

      omar@demo.example   {PASSWORD}   (a member; two messages wait for his answer)
      nora@demo.example   {PASSWORD}   (an admin and lead)

  No email leaves this computer; what would be sent is printed below.
  Press Ctrl+C here to stop. The demo data is then deleted.
""", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--web", type=Path, default=None, help="the built web app")
    args = parser.parse_args()
    work = work_dir(args.port)
    web = (args.web or work / "web").resolve()
    if not (web / "index.html").is_file():
        sys.exit(f"No built web app in {web}. Start scripts/demo-messages.ps1 instead.")
    prepare(args.port, work)

    from app import mailer
    from app.database import engine
    from migrate import upgrade

    mailer.send_message = fake_mail
    try:
        logging.disable(logging.INFO)  # twenty migration lines nobody needs here
        upgrade()
        logging.disable(logging.NOTSET)
        seed()
        serve(args.port, web)
    except KeyboardInterrupt:
        pass
    finally:
        engine.dispose()
        os.chdir(ROOT)
        shutil.rmtree(work, ignore_errors=True)
        print("Demo stopped, its data is deleted.")


if __name__ == "__main__":
    main()
