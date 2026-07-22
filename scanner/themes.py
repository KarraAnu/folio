"""Theme catalog (v7): durable investable sets over the judgment engine.

A theme is WHAT a name is (nuclear, AI picks-and-shovels); a channel is HOW it
was found. Themes are curated + scanner-found, bounded and comparable-within, so
"best nuclear name right now" becomes an answerable, maintainable question.
"""
from . import db

# seeded from the themes the media pass already surfaced in the user's data.
# members are drawn from names already judged so the cards populate immediately;
# the member-finder and the user expand from here.
SEED_THEMES = [
    ("Nuclear & SMR",
     "Advanced/modular nuclear (SMR, thorium, enrichment) and the utilities "
     "powering the AI datacenter demand surge.",
     "nuclear,uranium,smr,enrichment,reactor,thorium",
     ["LEU", "CCJ", "OKLO", "SMR", "UUUU", "UEC", "NRG", "CEG", "VST"]),
    ("Memory & Storage",
     "The memory/storage supercycle — DRAM, NAND, HBM — broadening from "
     "chipmakers into the AI buildout.",
     "memory,dram,nand,hbm,storage,flash",
     ["MU", "SNDK", "WDC", "STX"]),
    ("AI Networking & Optics",
     "Silicon photonics, co-packaged optics, and the interconnect/networking "
     "layer that scales AI datacenters.",
     "optics,photonics,networking,interconnect,ethernet,retimer",
     ["AVGO", "ANET", "CRDO", "ALAB", "COHR", "LITE", "MRVL", "TSEM"]),
    ("Datacenter Power & Cooling",
     "Electrical, thermal, and grid infrastructure for the datacenter buildout "
     "— power management, liquid cooling, on-site generation.",
     "power,cooling,grid,electrical,thermal,datacenter,utility",
     ["VRT", "ETN", "GEV", "FIX", "NRG", "VST", "CEG", "PWR"]),
    ("Defense & Autonomy",
     "Defense autonomy, drones, counter-UAS, and the consolidation of "
     "autonomous military systems.",
     "defense,drone,autonomy,counter-uas,missile,military",
     ["KTOS", "AVAV", "RCAT", "RDW", "LMT"]),
    ("Cybersecurity & SASE",
     "Shadow-AI governance driving SASE / cloud-security consolidation.",
     "cybersecurity,sase,cloud security,zero trust,identity",
     ["CRWD", "VRNS", "NET", "ZS", "PANW", "S"]),
    ("Quantum Computing",
     "Quantum hardware and the early-stage compute race.",
     "quantum,qubit,quantum computing",
     ["IONQ", "RGTI", "QBTS", "QTUM"]),
    ("Crypto Miners & Compute",
     "Bitcoin miners pivoting to AI/HPC compute, and crypto-levered names.",
     "bitcoin,mining,crypto,hpc,compute",
     ["CIFR", "WULF", "CORZ", "IREN", "CRWV"]),
]


def seed_default_themes(conn, progress=print) -> int:
    """Create the seed themes (idempotent) and map in members that exist in the
    universe or have been judged. Returns count of themes created/refreshed."""
    universe = db.universe_tickers(conn)
    judged = {r["ticker"] for r in conn.execute(
        "SELECT DISTINCT ticker FROM candidates WHERE vet_verdict IS NOT NULL")}
    known = universe | judged
    n = 0
    for name, desc, kw, members in SEED_THEMES:
        tid = db.create_theme(conn, name, desc, kw, source="seed")
        n += 1
        for t in members:
            # keep a member even if not yet in the universe cache but judged
            if not known or t in known or t in judged:
                db.add_theme_member(conn, tid, t, source="seed")
    progress(f"themes: seeded {n} themes")
    return n


MEMBERS_PROMPT = """You are mapping a stock investment theme to the US-listed public
companies that best express it. Theme:

name: {name}
description: {description}
keywords: {keywords}

List the strongest PUBLIC, US-listed (NYSE/Nasdaq) pure-or-major plays on this theme —
the names a thematic investor would actually consider. Prefer higher-conviction, liquid
names over a long tail. Include picks-and-shovels / enablers, not only the obvious
headliners. 8-15 tickers.

Rules: real, currently-listed US tickers only; skip private companies, foreign listings
without a US line, ETFs, and SPACs with no operating business. Do NOT include a company
unless you are confident it is publicly traded under that ticker.

Respond with ONLY a JSON object, no markdown fences:
{{"tickers": ["AAA", "BBB", ...]}}
"""


def find_theme_members(conn, theme_id: int, cfg: dict, progress=print,
                       cancel=None) -> list[str]:
    """LLM member-finder: propose names for a theme, keep the ones in the liquid
    universe, add them as scanner members. Returns the tickers added."""
    from .analyze import _run_claude
    from .budget import quota_block
    t = conn.execute("SELECT * FROM theme_catalog WHERE id=?", (theme_id,)).fetchone()
    if not t:
        return []
    block = quota_block(cfg)
    if block:
        progress(f"  theme-members: {block}")
        return []
    prompt = MEMBERS_PROMPT.format(name=t["name"], description=t["description"],
                                   keywords=t["keywords"])
    progress(f"  theme-members: asking claude for names in '{t['name']}'…")
    result = _run_claude(prompt, model=cfg.get("analyze", {}).get("extract_model", ""),
                         cancel=cancel, label=f"theme-members {t['name']}")
    proposed = [str(x).upper().strip() for x in result.get("tickers", []) if x]
    universe = db.universe_tickers(conn)
    existing = set(db.theme_member_tickers(conn, theme_id))
    added = []
    for tk in proposed:
        if universe and tk not in universe:
            continue  # keep it tradeable in our liquid set
        if tk in existing:
            continue
        db.add_theme_member(conn, theme_id, tk, source="scanner")
        added.append(tk)
    kept = "outside universe" if universe else "universe empty — kept all"
    progress(f"  theme-members: {len(proposed)} proposed, {len(added)} new added "
             f"({len(proposed) - len(added)} dup/{kept})")
    return added


def judge_theme(conn, theme_id: int, cfg: dict, progress=print, cancel=None):
    """Judge a theme as a whole = judge every member (reuses the manual path).
    Each member gets a fresh verdict; the card then ranks them within the set."""
    members = db.theme_member_tickers(conn, theme_id)
    if not members:
        progress("theme has no members — add names or run the finder first")
        return None
    t = conn.execute("SELECT name FROM theme_catalog WHERE id=?",
                     (theme_id,)).fetchone()
    progress(f"judging theme '{t['name']}' — {len(members)} names: {', '.join(members)}")
    from .judgment import run_judgment
    return run_judgment(cfg, conn, progress=progress, cancel=cancel, tickers=members)


def suggested_themes(conn, limit: int = 8) -> list[dict]:
    """Deterministic theme-finder: recent media-pass theme strings not yet
    represented in the catalog — candidates the user can promote."""
    have = {r["name"].lower() for r in conn.execute("SELECT name FROM theme_catalog")}
    rows = conn.execute(
        """SELECT t.name, COUNT(DISTINCT c.ticker) AS n,
                  GROUP_CONCAT(DISTINCT c.ticker) AS tickers
           FROM candidates c JOIN themes t ON t.id = c.theme_id
           JOIN runs r ON r.id = c.run_id
           WHERE t.name NOT IN
             ('Insider / congress buying','Analyst estimate-revision momentum',
              'Momentum + quality factor screen',
              'Post-earnings-announcement drift (fresh beat)',
              'Manual analysis request')
             AND r.started_at > datetime('now','-30 days')
           GROUP BY t.name ORDER BY n DESC""").fetchall()
    out = []
    for r in rows:
        # skip anything that's obviously the same as a catalog theme
        if any(w in r["name"].lower() for w in have):
            continue
        out.append({"name": r["name"], "n": r["n"],
                    "tickers": (r["tickers"] or "").split(",")})
        if len(out) >= limit:
            break
    return out
