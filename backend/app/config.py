"""Application settings, loaded from the environment with dev-friendly defaults."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

# Signing keys that are public (in this repo) and must never sign real tokens.
KNOWN_WEAK_SECRETS = frozenset({"dev-secret-change-me", "change-me", "local-test", ""})
MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "production" turns on the start-up checks below. docker-compose.yml sets
    # it for the server container, so it does not depend on the .env file.
    app_env: str = "development"

    # Override in production. The default exists so `uvicorn app.main:app` works
    # straight after a fresh clone; production refuses to start with it.
    secret_key: str = "dev-secret-change-me"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 8

    database_url: str = "sqlite:///./taskflow.db"

    # Vite's default dev server origins.
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    # --- agent hub ---------------------------------------------------------
    # Personal API tokens: the longest lifetime a person may pick.
    api_token_max_days: int = 90
    # Requests per minute. One uvicorn worker, so in-process buckets suffice.
    rate_login_per_minute: int = 5
    rate_token_reads_per_minute: int = 300
    rate_token_writes_per_minute: int = 60
    # Replies a bot may post in 24 hours on tasks it did not propose (threads
    # where someone tagged it or asked it). 0 turns bot replies off.
    bot_replies_per_day: int = 40
    # Messages the agents of one account may start in 24 hours, all together,
    # and the replies they may write in message threads. 0 turns it off.
    agent_messages_per_day: int = 10
    agent_message_replies_per_day: int = 40
    # Of those new messages, how many may go to everybody.
    agent_everybody_per_day: int = 2
    # How long the author of a message text may still edit it.
    message_edit_minutes: int = 15
    # Claims follow activity: each thing the holder does restarts the clock.
    # After the warn hours without activity the holder gets a reminder; after
    # the free hours the claim is freed and the task goes back to its lane.
    claim_idle_warn_hours: float = 24
    claim_idle_free_hours: float = 48
    # How often the background sweep runs, and "off" to stop it.
    claim_sweep_seconds: int = 600
    claim_sweeper: str = "on"
    # Comma-separated tag patterns (fnmatch) a review bot may add or remove:
    # the queue tags that route agent work. See app/review.py.
    review_tags: str = "cs-queue-*,cs-fallback"
    # Most tasks one POST /tasks/import call may carry.
    import_max_tasks: int = 200
    # Most tasks one POST /tasks/status-batch call may move.
    status_batch_max: int = 100
    # Comma-separated ID prefixes the text lint refuses (for example the
    # prefixes of a private tracker). Set on the server, never in this repo.
    lint_blocked_id_prefixes: str = ""
    # Comma-separated path fragments the lint refuses (private folders that
    # must never be named in the hub). Set on the server, never in this repo.
    lint_blocked_paths: str = ""

    # Attachments live on disk under this folder, named by content hash.
    files_dir: str = "./files"
    file_max_mb: int = 10
    # Total for all live attachments; protects a small server disk.
    files_total_mb: int = 200
    # Hosts a context link may point at (a host matches itself and its subdomains).
    context_url_hosts: str = "github.com,qader.com,qader.vip"

    # --- email notifications --------------------------------------------------
    # Gmail: smtp.gmail.com, port 587, STARTTLS, the account address as user
    # and an app password (needs 2-step verification on that account).
    # Email stays off until SMTP_HOST and SMTP_FROM are set.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_from_name: str = "Team hub"
    smtp_starttls: bool = True
    smtp_timeout_seconds: int = 20
    # Links in emails point here.
    hub_base_url: str = "http://127.0.0.1:5173"
    # Wait this long after a person's first unsent notification, then send
    # one email with everything pending for them.
    email_batch_seconds: int = 120
    email_poll_seconds: int = 30
    email_max_per_user_hour: int = 20
    # Gmail allows about 500 recipients a day on a normal account.
    email_max_per_day: int = 400
    email_max_attempts: int = 5
    # "auto": run the sender when SMTP is set; "off": never (tests, scripts).
    email_sender: str = "auto"

    # --- GitHub webhook -----------------------------------------------------
    # The webhook answers 404 until a secret is set. Use the same string in
    # GitHub > Settings > Webhooks > Secret.
    github_webhook_secret: str = ""
    # Repos whose events count, comma-separated owner/name.
    github_repos: str = ""
    # branch=state pairs for successful deploy workflow runs.
    github_deploy_rules: str = "develop=staging,main=production"
    # Task IDs in branch names and PR titles look like HUB-12.
    hub_id_prefix: str = "HUB"

    # --- platform logs (Loki through Grafana) ---------------------------------
    # The Logs page and `GET /logs` stay off until the URL, the Loki datasource
    # UID and the Grafana token are set. Set them on the server, never here.
    logs_grafana_url: str = ""
    # UID of the Loki datasource in Grafana (Connections > Data sources > Loki).
    logs_loki_uid: str = ""
    # A Viewer service-account token from Grafana.
    logs_grafana_token: str = ""
    # Cloudflare Access service token, when Grafana sits behind Access.
    logs_cf_client_id: str = ""
    logs_cf_client_secret: str = ""
    # Queries per person per minute, seconds before Loki gives up, and the
    # largest answer read from Loki.
    logs_rate_per_minute: int = 30
    logs_timeout_seconds: int = 20
    logs_max_bytes: int = 8_000_000
    # How long the service list from Loki is kept.
    logs_services_cache_seconds: int = 600

    @property
    def logs_configured(self) -> bool:
        return bool(self.logs_grafana_url and self.logs_loki_uid and self.logs_grafana_token)

    # --- Claude login sharing -----------------------------------------------
    # The relay (Apps Script) and the status job sign their posts with this.
    # /claude/ingest and /claude/status answer 404 until it is set.
    claude_relay_secret: str = ""
    # How long one person holds an account, and the most "More time" allows.
    claude_hold_minutes: int = 5
    claude_hold_max_minutes: int = 15
    # The relay is a minute or two behind: an email this late still goes to
    # the hold that just ended. A running hold gets at least this long once
    # an email arrives.
    claude_late_minutes: int = 3
    # Holds in a row, by at least two people, that end with no email before
    # the "forwarding may be off" alert.
    claude_no_email_holds: int = 3
    claude_extend_on_code_minutes: int = 2
    # A code older than this shows as expired.
    claude_code_minutes: int = 10
    # Relayed emails are deleted after this.
    claude_item_hours: int = 24
    # Posts older than this are refused (replay guard).
    claude_post_max_age_seconds: int = 600
    # Alerts about the relay (silent, unknown email format, a login email with
    # no hold, holds that keep getting no email) go to this Telegram chat
    # when both are set; they always show on the page for admins.
    claude_alert_telegram_token: str = ""
    claude_alert_telegram_chat: str = ""
    # The relay checks in every few minutes; silent this long means it stopped.
    claude_relay_silent_minutes: int = 15
    # "auto": the watcher thread runs; "off": never (tests).
    claude_watch: str = "auto"
    claude_watch_seconds: int = 60
    # Usage older than this shows greyed and counts less for the suggestion.
    claude_usage_stale_hours: int = 6
    # A team member's sign-in through the hub is shown as lasting about this
    # long ("login ends about 2 Jan"); an estimate, Claude does not say.
    claude_member_login_days: int = 28
    # The agent fleet view (POST /claude/fleet): pushes kept this long, and a
    # snapshot older than this many minutes shows as stale.
    claude_fleet_keep_hours: int = 24
    claude_fleet_stale_minutes: int = 20

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)


def check_production_settings(s: "Settings") -> None:
    """Refuse to run in production with a public or short signing key."""
    if s.app_env.lower() != "production":
        return
    if s.secret_key in KNOWN_WEAK_SECRETS or len(s.secret_key) < MIN_SECRET_LENGTH:
        raise RuntimeError(
            "SECRET_KEY is a known default or shorter than "
            f"{MIN_SECRET_LENGTH} characters. Set a random one in the server env file: "
            'python3 -c "import secrets; print(secrets.token_urlsafe(48))"'
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
