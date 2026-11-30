"""A starter list of companies whose public job boards were checked on 2026-11-30 (all returned open jobs).

"Add verified companies" in Settings merges these into config.yaml. Companies change platforms now and
then; a slug that stops working is simply skipped with a warning when fetching.
"""

DIRECTORY = {
    "greenhouse": [
        "stripe", "databricks", "mongodb", "gitlab", "okta", "zscaler", "twilio", "rubrik", "elastic", "samsara",
        "hackerrank", "airbnb", "dropbox", "coinbase", "robinhood", "discord", "figma", "cloudflare", "datadog", "reddit",
        "pinterest", "lyft", "instacart", "asana", "gusto", "brex", "chime", "affirm", "flexport", "intercom",
        "squarespace", "roblox", "anthropic", "scaleai", "waymo", "druva", "groww", "inmobi", "highradius", "n26",
        "monzo", "wise", "duolingo", "calendly", "gemini", "checkr", "carta", "faire", "zocdoc", "doximity", "nextdoor",
        "sofi", "airtable", "cockroachlabs", "fivetran", "mixpanel", "yugabyte", "sumologic", "newrelic", "pagerduty",
        "launchdarkly", "netlify", "zoominfo", "epicgames", "riotgames", "twitch",
    ],
    "lever": ["meesho", "zeta", "cred", "paytm", "palantir", "spotify", "pocketfm", "fampay", "porter", "fi"],
    "ashby": [
        "openai", "notion", "linear", "ramp", "supabase", "posthog", "replit", "perplexity", "cohere", "elevenlabs",
        "runway", "hightouch", "zapier", "temporal", "modal", "attio", "harvey", "cognition", "ollama", "langchain",
        "pinecone", "weaviate", "neon", "render", "railway", "1password", "docker", "warp", "benchling", "plaid",
    ],
    "smartrecruiters": ["BoschGroup", "ServiceNow", "Ubisoft2", "Sixt", "AbbVie", "Experian", "WesternDigital",
                        "Freshworks", "Swiggy", "McDonaldsCorporation"],
    "workable": ["blueground", "skroutz", "epignosis"],
    "recruitee": ["bunq"],
}


def total() -> int:
    return sum(len(v) for v in DIRECTORY.values())


def merge_into(sources: dict) -> int:
    """Add the directory to the user's job_sources (keeps theirs). Returns how many were new."""
    added = 0
    for platform, slugs in DIRECTORY.items():
        have = {str(s).lower() for s in sources.get(platform) or []}
        current = list(sources.get(platform) or [])
        for s in slugs:
            if s.lower() not in have:
                current.append(s)
                added += 1
        sources[platform] = current
    return added
