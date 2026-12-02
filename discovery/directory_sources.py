"""Public company directories and curated India/AI/SaaS domains for ATS discovery."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

import httpx


logger = logging.getLogger("job_hunter.discovery.directories")

YC_OSS_HIRING_URL = "https://yc-oss.github.io/api/companies/hiring.json"


@dataclass(frozen=True)
class CompanySeed:
    """Real company name and website domain queued for live ATS validation."""

    name: str
    website: str
    priority: Literal["high", "medium", "low"] = "medium"


# Curated India-first product, AI, SaaS, fintech, and global R&D company websites.
# Board tokens are NEVER assumed here; CompanyFinder discovers and live-validates each.
CURATED_COMPANY_SEEDS: tuple[CompanySeed, ...] = (
    # Indian AI Startups & Product/SaaS Leaders
    CompanySeed("Sarvam AI", "https://www.sarvam.ai", "high"),
    CompanySeed("Krutrim", "https://chat.olakrutrim.com", "high"),
    CompanySeed("Composio", "https://composio.dev", "high"),
    CompanySeed("Portkey", "https://portkey.ai", "high"),
    CompanySeed("Yellow.ai", "https://yellow.ai", "high"),
    CompanySeed("Haptik", "https://www.haptik.ai", "high"),
    CompanySeed("Uniphore", "https://www.uniphore.com", "high"),
    CompanySeed("Mad Street Den", "https://www.madstreetden.com", "high"),
    CompanySeed("Qure.ai", "https://www.qure.ai", "high"),
    CompanySeed("SigTuple", "https://sigtuple.com", "high"),
    CompanySeed("Niramai", "https://www.niramai.com", "high"),
    CompanySeed("Wysa", "https://www.wysa.io", "high"),
    CompanySeed("Leena AI", "https://leena.ai", "high"),
    CompanySeed("Verloop.io", "https://verloop.io", "high"),
    CompanySeed("Gupshup", "https://www.gupshup.io", "high"),
    CompanySeed("Kore.ai", "https://kore.ai", "high"),
    CompanySeed("Moveworks", "https://www.moveworks.com", "high"),
    CompanySeed("Kula", "https://www.kula.ai", "high"),
    CompanySeed("Pixis", "https://pixis.ai", "high"),
    CompanySeed("Rocketium", "https://rocketium.com", "high"),
    CompanySeed("murf.ai", "https://murf.ai", "high"),
    CompanySeed("Rephrase.ai", "https://www.rephrase.ai", "high"),
    CompanySeed("HyperVerge", "https://hyperverge.co", "high"),
    CompanySeed("Kovai.co", "https://www.kovai.co", "high"),
    CompanySeed("Facilio", "https://facilio.com", "high"),
    CompanySeed("SurveySparrow", "https://surveysparrow.com", "high"),
    CompanySeed("Hippo Video", "https://www.hippovideo.io", "high"),
    CompanySeed("GupShup", "https://gupshup.io", "high"),
    CompanySeed("Zoho", "https://www.zoho.com", "high"),
    CompanySeed("Freshworks", "https://www.freshworks.com", "high"),
    CompanySeed("Chargebee", "https://www.chargebee.com", "high"),
    CompanySeed("Kissflow", "https://kissflow.com", "high"),
    CompanySeed("Rocketlane", "https://www.rocketlane.com", "high"),
    CompanySeed("SuperOps", "https://superops.com", "high"),
    CompanySeed("Everstage", "https://www.everstage.com", "high"),
    CompanySeed("Spendflo", "https://www.spendflo.com", "high"),
    CompanySeed("Facets.cloud", "https://facets.cloud", "high"),
    CompanySeed("Hasura", "https://hasura.io", "high"),
    CompanySeed("Appsmith", "https://www.appsmith.com", "high"),
    CompanySeed("ToolJet", "https://www.tooljet.com", "high"),
    CompanySeed("Chatwoot", "https://www.chatwoot.com", "high"),
    CompanySeed("Signoz", "https://signoz.io", "high"),
    CompanySeed("Last9", "https://last9.io", "high"),
    CompanySeed("DevRev", "https://devrev.ai", "high"),
    CompanySeed("Atlan", "https://atlan.com", "high"),
    CompanySeed("Hevo Data", "https://hevodata.com", "high"),
    CompanySeed("Sprinto", "https://sprinto.com", "high"),
    CompanySeed("Scrut Automation", "https://www.scrut.io", "high"),
    CompanySeed("Vahan", "https://vahan.co", "high"),
    CompanySeed("Nanonets", "https://nanonets.com", "high"),
    CompanySeed("Khatabook", "https://khatabook.com", "high"),
    CompanySeed("Dukaan", "https://mydukaan.io", "high"),
    CompanySeed("100ms", "https://www.100ms.live", "high"),
    CompanySeed("Dyte", "https://dyte.io", "high"),
    CompanySeed("Toplyne", "https://www.toplyne.io", "high"),
    CompanySeed("Clara", "https://www.clara.so", "high"),
    CompanySeed("HighRadius", "https://www.highradius.com", "high"),
    CompanySeed("Druva", "https://www.druva.com", "high"),
    CompanySeed("Mindtickle", "https://www.mindtickle.com", "high"),
    CompanySeed("Whatfix", "https://whatfix.com", "high"),
    CompanySeed("Icertis", "https://www.icertis.com", "high"),
    CompanySeed("Zenoti", "https://www.zenoti.com", "high"),
    CompanySeed("Darwinbox", "https://darwinbox.com", "high"),
    CompanySeed("Keka", "https://www.keka.com", "high"),
    CompanySeed("LeadSquared", "https://www.leadsquared.com", "high"),
    CompanySeed("CleverTap", "https://clevertap.com", "high"),
    CompanySeed("MoEngage", "https://www.moengage.com", "high"),
    CompanySeed("WebEngage", "https://webengage.com", "high"),
    CompanySeed("Wingify", "https://vwo.com", "high"),
    CompanySeed("Innovaccer", "https://innovaccer.com", "high"),
    CompanySeed("Amagi", "https://www.amagi.com", "high"),
    CompanySeed("Capillary", "https://www.capillarytech.com", "high"),
    CompanySeed("Plum", "https://www.plumhq.com", "high"),
    CompanySeed("Loop Health", "https://www.loophealth.com", "high"),
    CompanySeed("Juspay", "https://juspay.in", "high"),
    CompanySeed("Cashfree", "https://www.cashfree.com", "high"),
    CompanySeed("Easebuzz", "https://easebuzz.in", "high"),
    CompanySeed("PhonePe", "https://www.phonepe.com", "high"),
    CompanySeed("Paytm", "https://paytm.com", "high"),
    CompanySeed("BharatPe", "https://bharatpe.com", "high"),
    CompanySeed("Pine Labs", "https://www.pinelabs.com", "high"),
    CompanySeed("Zeta", "https://www.zeta.tech", "high"),
    CompanySeed("Perfios", "https://www.perfios.com", "high"),
    CompanySeed("Finbox", "https://finbox.in", "high"),
    CompanySeed("Setu", "https://setu.co", "high"),
    CompanySeed("Jupiter", "https://jupiter.money", "high"),
    CompanySeed("Fi Money", "https://fi.money", "high"),
    CompanySeed("Niyo", "https://goniyo.com", "high"),
    CompanySeed("Slice", "https://www.sliceit.com", "high"),
    CompanySeed("OneCard", "https://www.getonecard.app", "high"),
    CompanySeed("INDmoney", "https://www.indmoney.com", "high"),
    CompanySeed("Smallcase", "https://www.smallcase.com", "high"),
    CompanySeed("Dhan", "https://dhan.co", "high"),
    CompanySeed("Acko", "https://www.acko.com", "high"),
    CompanySeed("Digit Insurance", "https://www.godigit.com", "high"),
    CompanySeed("Policybazaar", "https://www.policybazaar.com", "high"),
    CompanySeed("Turtlemint", "https://www.turtlemint.com", "high"),
    CompanySeed("Flipkart", "https://www.flipkartcareers.com", "high"),
    CompanySeed("Meesho", "https://www.meesho.io", "high"),
    CompanySeed("Zomato", "https://www.zomato.com", "high"),
    CompanySeed("Zepto", "https://www.zeptonow.com", "high"),
    CompanySeed("Blinkit", "https://blinkit.com", "high"),
    CompanySeed("BigBasket", "https://www.bigbasket.com", "high"),
    CompanySeed("Licious", "https://www.licious.in", "high"),
    CompanySeed("Urban Company", "https://www.urbancompany.com", "high"),
    CompanySeed("NoBroker", "https://www.nobroker.in", "high"),
    CompanySeed("Porter", "https://porter.in", "high"),
    CompanySeed("Delhivery", "https://www.delhivery.com", "high"),
    CompanySeed("Shiprocket", "https://www.shiprocket.in", "high"),
    CompanySeed("Cars24", "https://www.cars24.com", "high"),
    CompanySeed("Spinny", "https://www.spinny.com", "high"),
    CompanySeed("Ather Energy", "https://www.atherenergy.com", "high"),
    CompanySeed("InMobi", "https://www.inmobi.com", "high"),
    CompanySeed("Glance", "https://glance.com", "high"),
    CompanySeed("ShareChat", "https://sharechat.com", "high"),
    CompanySeed("Dream11", "https://www.dreamsports.group", "high"),
    CompanySeed("Games24x7", "https://www.games24x7.com", "high"),
    CompanySeed("Myntra", "https://careers.myntra.com", "high"),
    CompanySeed("Nykaa", "https://www.nykaa.com", "high"),
    CompanySeed("Lenskart", "https://www.lenskart.com", "high"),
    CompanySeed("MakeMyTrip", "https://www.makemytrip.com", "high"),
    CompanySeed("Goibibo", "https://www.goibibo.com", "high"),
    CompanySeed("Ixigo", "https://www.ixigo.com", "high"),
    CompanySeed("Redbus", "https://www.redbus.in", "high"),
    CompanySeed("Practo", "https://www.practo.com", "high"),
    CompanySeed("Pharmeasy", "https://pharmeasy.in", "high"),
    CompanySeed("1mg", "https://www.1mg.com", "high"),
    CompanySeed("Cult.fit", "https://www.cult.fit", "high"),
    CompanySeed("UpGrad", "https://www.upgrad.com", "high"),
    CompanySeed("Scaler", "https://www.scaler.com", "high"),
    CompanySeed("PhysicsWallah", "https://www.pw.live", "high"),
    CompanySeed("Turing", "https://www.turing.com", "high"),
    CompanySeed("SpotDraft", "https://www.spotdraft.com", "high"),
    CompanySeed("Rocket.Chat", "https://www.rocket.chat", "medium"),
    CompanySeed("SigNoz", "https://signoz.io", "high"),
    CompanySeed("Swiggy", "https://www.swiggy.com", "high"),
    CompanySeed("CRED", "https://cred.club", "high"),
    CompanySeed("Clear", "https://cleartax.in", "high"),
    CompanySeed("Navi", "https://navi.com", "high"),
    CompanySeed("Udaan", "https://udaan.com", "high"),
    CompanySeed("PayU", "https://payu.in", "high"),
    CompanySeed("Rapido", "https://www.rapido.bike", "high"),
    CompanySeed("Shadowfax", "https://www.shadowfax.in", "high"),
    CompanySeed("Vymo", "https://www.getvymo.com", "high"),
    CompanySeed("Thoughtworks", "https://www.thoughtworks.com", "high"),
    CompanySeed("Sirion", "https://www.sirion.ai", "high"),
    CompanySeed("Exotel", "https://exotel.com", "high"),
    CompanySeed("Kuku FM", "https://kukufm.com", "high"),
    CompanySeed("Pratilipi", "https://www.pratilipi.com", "high"),
    CompanySeed("Classplus", "https://classplusapp.com", "high"),
    CompanySeed("CoinDCX", "https://coindcx.com", "high"),
    CompanySeed("CoinSwitch", "https://coinswitch.co", "high"),
    CompanySeed("Jar", "https://www.myjar.app", "high"),
    CompanySeed("KreditBee", "https://www.kreditbee.in", "high"),
    # Global AI / Data / Cloud / SaaS / MNCs with strong India R&D or Remote India hubs
    CompanySeed("Anthropic", "https://www.anthropic.com", "medium"),
    CompanySeed("OpenAI", "https://openai.com", "medium"),
    CompanySeed("Cohere", "https://cohere.com", "medium"),
    CompanySeed("Scale AI", "https://scale.com", "medium"),
    CompanySeed("Weights & Biases", "https://wandb.ai", "medium"),
    CompanySeed("Together AI", "https://www.together.ai", "medium"),
    CompanySeed("Perplexity", "https://www.perplexity.ai", "medium"),
    CompanySeed("Modal", "https://modal.com", "medium"),
    CompanySeed("Anyscale", "https://www.anyscale.com", "medium"),
    CompanySeed("Databricks", "https://www.databricks.com", "high"),
    CompanySeed("Confluent", "https://www.confluent.io", "high"),
    CompanySeed("MongoDB", "https://www.mongodb.com", "high"),
    CompanySeed("Elastic", "https://www.elastic.co", "high"),
    CompanySeed("Snowflake", "https://www.snowflake.com", "high"),
    CompanySeed("Cloudflare", "https://www.cloudflare.com", "high"),
    CompanySeed("Datadog", "https://www.datadoghq.com", "high"),
    CompanySeed("Grafana Labs", "https://grafana.com", "medium"),
    CompanySeed("GitLab", "https://about.gitlab.com", "medium"),
    CompanySeed("Supabase", "https://supabase.com", "medium"),
    CompanySeed("Vercel", "https://vercel.com", "medium"),
    CompanySeed("PostHog", "https://posthog.com", "medium"),
    CompanySeed("Retool", "https://retool.com", "medium"),
    CompanySeed("Linear", "https://linear.app", "medium"),
    CompanySeed("Figma", "https://www.figma.com", "high"),
    CompanySeed("Notion", "https://www.notion.so", "medium"),
    CompanySeed("Atlassian", "https://www.atlassian.com", "high"),
    CompanySeed("Stripe", "https://stripe.com", "high"),
    CompanySeed("Rippling", "https://www.rippling.com", "high"),
    CompanySeed("Deel", "https://www.deel.com", "medium"),
    CompanySeed("Remote", "https://remote.com", "medium"),
    CompanySeed("Coinbase", "https://www.coinbase.com", "high"),
    CompanySeed("Uber", "https://www.uber.com", "high"),
    CompanySeed("Airbnb", "https://www.airbnb.com", "high"),
    CompanySeed("Rubrik", "https://www.rubrik.com", "high"),
    CompanySeed("Cohesity", "https://www.cohesity.com", "high"),
    CompanySeed("Nutanix", "https://www.nutanix.com", "high"),
    CompanySeed("SentinelOne", "https://www.sentinelone.com", "high"),
    CompanySeed("CrowdStrike", "https://www.crowdstrike.com", "high"),
    CompanySeed("Palo Alto Networks", "https://www.paloaltonetworks.com", "high"),
    CompanySeed("Zscaler", "https://www.zscaler.com", "high"),
    CompanySeed("Okta", "https://www.okta.com", "high"),
    CompanySeed("Twilio", "https://www.twilio.com", "high"),
    CompanySeed("Plaid", "https://plaid.com", "medium"),
    CompanySeed("ServiceNow", "https://www.servicenow.com", "high"),
    CompanySeed("Salesforce", "https://www.salesforce.com", "high"),
    CompanySeed("Intuit", "https://www.intuit.com", "high"),
    CompanySeed("PayPal", "https://www.paypal.com", "high"),
    CompanySeed("Visa", "https://www.visa.com", "high"),
    CompanySeed("Mastercard", "https://www.mastercard.com", "high"),
    CompanySeed("Cisco", "https://www.cisco.com", "high"),
    CompanySeed("NVIDIA", "https://www.nvidia.com", "high"),
    CompanySeed("AMD", "https://www.amd.com", "high"),
    CompanySeed("Qualcomm", "https://www.qualcomm.com", "high"),
    CompanySeed("Arista Networks", "https://www.arista.com", "high"),
    CompanySeed("Juniper Networks", "https://www.juniper.net", "high"),
    CompanySeed("Synopsys", "https://www.synopsys.com", "high"),
    CompanySeed("Cadence", "https://www.cadence.com", "high"),
    CompanySeed("ThoughtSpot", "https://www.thoughtspot.com", "high"),
    CompanySeed("Sprinklr", "https://www.sprinklr.com", "high"),
    CompanySeed("Harness", "https://www.harness.io", "high"),
    CompanySeed("Tekion", "https://tekion.com", "high"),
    CompanySeed("Fivetran", "https://www.fivetran.com", "high"),
    CompanySeed("dbt Labs", "https://www.getdbt.com", "medium"),
    CompanySeed("Astronomer", "https://www.astronomer.io", "medium"),
    CompanySeed("Weights and Biases", "https://wandb.ai", "medium"),
    CompanySeed("Baseten", "https://www.baseten.co", "medium"),
    CompanySeed("LangChain", "https://www.langchain.com", "medium"),
    CompanySeed("LlamaIndex", "https://www.llamaindex.ai", "medium"),
    CompanySeed("Pinecone", "https://www.pinecone.io", "medium"),
    CompanySeed("Qdrant", "https://qdrant.tech", "medium"),
    CompanySeed("Weaviate", "https://weaviate.io", "medium"),
    CompanySeed("Arize AI", "https://arize.com", "medium"),
    CompanySeed("Honeycomb", "https://www.honeycomb.io", "medium"),
    CompanySeed("LaunchDarkly", "https://launchdarkly.com", "medium"),
    CompanySeed("Algolia", "https://www.algolia.com", "medium"),
    CompanySeed("Contentful", "https://www.contentful.com", "medium"),
    CompanySeed("Webflow", "https://webflow.com", "medium"),
    CompanySeed("Airtable", "https://www.airtable.com", "medium"),
    CompanySeed("Miro", "https://miro.com", "medium"),
    CompanySeed("Canva", "https://www.canva.com", "medium"),
    CompanySeed("Automattic", "https://automattic.com", "medium"),
    CompanySeed("Canonical", "https://canonical.com", "medium"),
    CompanySeed("Sourcegraph", "https://sourcegraph.com", "medium"),
    CompanySeed("Raycast", "https://www.raycast.com", "medium"),
    CompanySeed("Replit", "https://replit.com", "medium"),
    CompanySeed("Anysphere", "https://cursor.com", "medium"),
    CompanySeed("Sierra", "https://sierra.ai", "medium"),
    CompanySeed("Hebbia", "https://www.hebbia.ai", "medium"),
    CompanySeed("Gorgias", "https://www.gorgias.com", "medium"),
    CompanySeed("Amplitude", "https://amplitude.com", "medium"),
    CompanySeed("Mixpanel", "https://mixpanel.com", "medium"),
    CompanySeed("Segment", "https://segment.com", "medium"),
    CompanySeed("Klaviyo", "https://www.klaviyo.com", "medium"),
    CompanySeed("Braze", "https://www.braze.com", "high"),
    CompanySeed("HubSpot", "https://www.hubspot.com", "high"),
    CompanySeed("Zendesk", "https://www.zendesk.com", "high"),
    CompanySeed("Toast", "https://pos.toasttab.com", "high"),
    CompanySeed("Coursera", "https://www.coursera.org", "high"),
    CompanySeed("Duolingo", "https://www.duolingo.com", "medium"),
    CompanySeed("Discord", "https://discord.com", "medium"),
    CompanySeed("Reddit", "https://www.redditinc.com", "medium"),
    CompanySeed("Pinterest", "https://www.pinterest.com", "medium"),
    CompanySeed("Lyft", "https://www.lyft.com", "medium"),
    CompanySeed("DoorDash", "https://www.doordash.com", "medium"),
    CompanySeed("Instacart", "https://www.instacart.com", "medium"),
    CompanySeed("Robinhood", "https://robinhood.com", "medium"),
    CompanySeed("Ramp", "https://ramp.com", "medium"),
    CompanySeed("Brex", "https://www.brex.com", "medium"),
    CompanySeed("Mercury", "https://mercury.com", "medium"),
    CompanySeed("Vanta", "https://www.vanta.com", "medium"),
    CompanySeed("Drata", "https://drata.com", "medium"),
    CompanySeed("Checkr", "https://checkr.com", "medium"),
    CompanySeed("Lattice", "https://lattice.com", "medium"),
    CompanySeed("Carta", "https://carta.com", "medium"),
    CompanySeed("Meesho", "https://meesho.com", "high"),
    CompanySeed("Turing", "https://turing.com", "high"),
)


def _normalize_host(url: str) -> str:
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


async def fetch_yc_oss_hiring_seeds(client: httpx.AsyncClient) -> list[CompanySeed]:
    """Fetch hiring startup seeds from public yc-oss API, prioritizing India & AI/SaaS."""
    try:
        resp = await client.get(YC_OSS_HIRING_URL, follow_redirects=True)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list):
            return []
    except Exception as exc:
        logger.warning("Failed fetching yc-oss hiring directory: %s", exc)
        return []

    india_seeds: list[CompanySeed] = []
    ai_saas_remote_seeds: list[CompanySeed] = []
    other_seeds: list[CompanySeed] = []

    for row in payload:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        website = str(row.get("website") or "").strip()
        if not name or not website or not website.startswith(("http://", "https://")):
            continue

        regions = " ".join(str(x) for x in (row.get("regions") or [])).lower()
        all_locations = str(row.get("all_locations") or "").lower()
        tags = " ".join(str(x) for x in (row.get("tags") or [])).lower()
        one_liner = str(row.get("one_liner") or "").lower()
        blob = f"{regions} {all_locations} {tags} {one_liner}"

        if any(
            loc in blob
            for loc in (
                "tamil nadu",
                "chennai",
                "coimbatore",
                "madurai",
                "trichy",
                "hosur",
                "salem",
                "bengaluru",
                "bangalore",
                "india",
            )
        ):
            india_seeds.append(CompanySeed(name=name, website=website, priority="high"))
        elif any(
            kw in blob
            for kw in (
                "artificial intelligence",
                "generative ai",
                "machine learning",
                "developer tools",
                "saas",
                "b2b",
                "remote",
                "llm",
            )
        ):
            ai_saas_remote_seeds.append(CompanySeed(name=name, website=website, priority="medium"))
        else:
            other_seeds.append(CompanySeed(name=name, website=website, priority="low"))

    return india_seeds + ai_saas_remote_seeds + other_seeds


async def gather_discovery_seeds(
    *,
    configured_urls: list[str],
    client: httpx.AsyncClient,
    use_yc_oss: bool = True,
) -> list[CompanySeed]:
    """Merge configured URLs, curated India/AI seeds, and public YC OSS hiring seeds."""
    combined: list[CompanySeed] = []
    seen_hosts: set[str] = set()

    def _add(seed: CompanySeed) -> None:
        host = _normalize_host(seed.website)
        if not host or host in seen_hosts:
            return
        seen_hosts.add(host)
        combined.append(seed)

    for raw_url in configured_urls:
        url = raw_url.strip()
        if not url:
            continue
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        host = _normalize_host(url)
        root = host.split(".")[0].replace("-", " ").title() or host
        _add(CompanySeed(name=root, website=url, priority="medium"))

    for seed in CURATED_COMPANY_SEEDS:
        _add(seed)

    if use_yc_oss:
        for seed in await fetch_yc_oss_hiring_seeds(client):
            _add(seed)

    return combined

