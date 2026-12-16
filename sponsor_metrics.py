"""Daily sponsor counters only. The caller owns the SQLite transaction."""

from datetime import date, datetime, timezone
from urllib.parse import urlsplit


def setup(db):
    db.execute("""create table if not exists sponsor_events(
        sponsor_id integer not null, day text not null, channel text not null,
        impressions integer not null default 0, clicks integer not null default 0,
        primary key(sponsor_id, day, channel))""")


def _event_day(channel, day):
    if channel not in ("web", "email", "mcp", "api"):
        raise ValueError("Invalid sponsor channel")
    if day is None:
        return datetime.now(timezone.utc).date().isoformat()
    return date.fromisoformat(str(day)).isoformat()


def _increment(db, sponsor_id, day, channel, impressions=0, clicks=0):
    db.execute(
        """insert into sponsor_events (sponsor_id, day, channel, impressions, clicks)
           select id, ?, ?, ?, ? from sponsors where id=?
           on conflict(sponsor_id, day, channel) do update set
             impressions=impressions+excluded.impressions,
             clicks=clicks+excluded.clicks""",
        (day, channel, impressions, clicks, sponsor_id),
    )


def record_impression(db, sponsor_id, channel="web", count=1, day=None):
    if type(count) is not int or count < 1:
        raise ValueError("Impression count must be a positive integer")
    _increment(db, sponsor_id, _event_day(channel, day), channel, impressions=count)


def record_click(db, sponsor_id, channel="web", day=None):
    """Count a click only when there is a usable HTTPS destination."""
    day = _event_day(channel, day)
    row = db.execute("select url from sponsors where id=?", (sponsor_id,)).fetchone()
    if not row:
        return None
    url = row[0]
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.port == 0
            or "\\" in url
            or any(c.isspace() for c in url)
        ):
            return None
    except ValueError:
        return None
    _increment(db, sponsor_id, day, channel, clicks=1)
    return url


def _ctr(clicks, impressions):
    return round(100 * clicks / impressions, 2) if impressions else 0.0


def campaign_report(db, sponsor_id=None):
    """Return one campaign or all campaigns, including sponsors without events."""
    query = """select s.id, s.name, s.url, s.slot_type, s.active,
                      e.day, e.channel, e.impressions, e.clicks
               from sponsors s left join sponsor_events e on e.sponsor_id=s.id"""
    params = ()
    if sponsor_id is not None:
        query += " where s.id=?"
        params = (sponsor_id,)
    query += " order by s.id desc, e.day, e.channel"

    reports = []
    for sid, name, url, slot, active, day, channel, impressions, clicks in db.execute(query, params):
        if not reports or reports[-1]["sponsor_id"] != sid:
            report = dict(sponsor_id=sid, name=name, url=url, slot_type=slot,
                          active=bool(active), total_impressions=0, total_clicks=0,
                          ctr_pct=0.0, by_channel={}, by_day=[])
            reports.append(report)
        if day is None:
            continue
        report["total_impressions"] += impressions
        report["total_clicks"] += clicks
        days = report["by_day"]
        if not days or days[-1]["day"] != day:
            days.append(dict(day=day, impressions=0, clicks=0))
        channel_stats = report["by_channel"].setdefault(channel, dict(impressions=0, clicks=0))
        for stats in (days[-1], channel_stats):
            stats["impressions"] += impressions
            stats["clicks"] += clicks
            stats["ctr_pct"] = _ctr(stats["clicks"], stats["impressions"])

    for report in reports:
        report["ctr_pct"] = _ctr(report["total_clicks"], report["total_impressions"])
    if sponsor_id is not None:
        return reports[0] if reports else None
    return reports


def render_report_text(report):
    """Format a single campaign for a sponsor email."""
    def summary(clicks, impressions, ctr):
        return (
            f"{clicks:,} click{'s' if clicks != 1 else ''}, "
            f"{impressions:,} impression{'s' if impressions != 1 else ''}, "
            f"{ctr:.2f}% CTR"
        )

    def detail(label, stats):
        values = summary(stats["clicks"], stats["impressions"], stats["ctr_pct"])
        return f"- {label} — {values}"

    totals = summary(
        report["total_clicks"], report["total_impressions"], report["ctr_pct"]
    )
    lines = [
        f"Slop Letter Sponsor Report — {totals}",
        "",
        f"{report['name']} ({report['slot_type']})",
        report["url"],
    ]
    if report["by_channel"]:
        lines.extend(["", "By channel"])
        for channel, stats in sorted(report["by_channel"].items()):
            lines.append(detail(channel, stats))
        lines.extend(["", "By day (UTC)"])
        for stats in report["by_day"]:
            lines.append(detail(stats["day"], stats))
    return "\n".join(lines)
