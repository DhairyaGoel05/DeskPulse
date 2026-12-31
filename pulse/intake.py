"""Employee guidance. No writes, no device actions, no tools with side effects."""

import re
import unicodedata
from typing import TypedDict, Literal
from pydantic import BaseModel, ConfigDict
from langgraph.graph import StateGraph, START, END

# Key, owning team, reviewed article, clarifier and two scoped answers.
ARTICLES = {
    "audio": (
        "Collaboration support",
        "Microphone or meeting audio",
        "Is this limited to one meeting app?",
        "Check the microphone selected inside the meeting app. Try its built-in test call and tell IT whether the input meter moves.",
        "Compare the input selected under Windows Sound with the connected headset. Report whether any app detects audio.",
    ),
    "network": (
        "Network support",
        "VPN or network access",
        "Is just one site or application affected?",
        "Share the name of the affected work service and the approximate time with IT. A connected VPN alone cannot confirm application access.",
        "Check whether other approved work sites load. Record whether the problem also affects a colleague. Avoid changing managed network settings.",
    ),
    "access": (
        "Identity services",
        "Access and permissions",
        "Did you previously have access?",
        "Report the name of the resource, when it last worked and the error code without personal data. IT can check whether an entitlement changed.",
        "Use Request a service for a new entitlement. Provide the resource and business reason. The resource owner must authorize access.",
    ),
    "account": (
        "Identity services",
        "Sign-in and account recovery",
        "Does the same sign-in issue occur in other company apps?",
        "Use your organization’s approved account recovery channel. If unavailable, contact IT for identity verification.",
        "Tell the identity team which app rejected the sign-in. Do not share passwords, codes or recovery links.",
    ),
    "hardware": (
        "Hardware support",
        "Hardware or physical damage",
        "Is there visible damage or a physical safety concern?",
        "Avoid testing damaged equipment. Follow your workplace safety process and contact the hardware team using an alternate device.",
        "Report the component, when it stopped working and whether the problem is intermittent. Request hardware support.",
    ),
    "performance": (
        "Desktop support",
        "Slow device or low disk space",
        "Does this affect multiple apps?",
        "Compare recent load and free space under Device health. For intermittent issues, include the approximate time and what you were doing.",
        "Record the app and the step that slows down. Brief CPU readings can miss a long wait inside an application.",
    ),
    "search": (
        "Desktop support",
        "Windows Search",
        "Does the problem affect all Windows searches?",
        "Record one reproducible search that returns no results. IT can compare this with the measured Search state.",
        "Identify the affected location without sharing private filenames. Search can be running while one result is still missing.",
    ),
    "software": (
        "Software services",
        "Software or license request",
        "Is this a new installation or entitlement?",
        "Choose Request a service. Include the product name, business reason and required edition. IT reviews licensing and approval.",
        "Describe the error and whether the existing installation opens. An installation request cannot repair a damaged application.",
    ),
    "app": (
        "Application support",
        "Application failure or incorrect results",
        "Can you reproduce the problem in one application?",
        "Include the app name, the last step, expected result and observed result. Use fictional examples for sensitive data.",
        "Note the time and symptoms across apps. IT can compare the incident with recent releases.",
    ),
    "security": (
        "Security operations",
        "Security concern",
        "Is an account or device potentially exposed?",
        "Use your organization’s official security reporting channel immediately. Do not paste suspicious links, passwords or codes here.",
        "Use the official security channel. Describe the event without copying links or sensitive content.",
    ),
    "general": (
        "Service desk",
        "General IT help",
        "Is your work blocked?",
        "Choose Work blocked when filing a ticket. Include when the issue began and the business task affected.",
        "Describe the expected result and what happened. You can send a ticket or request a callback at any time.",
    ),
}
# Terminology belongs to this application, never supplied by the request.
WORDS = {
    "security": r"virus(?:es)?|ransomware|spyware|trojan|keylogger|scams?|scammed|scammer|impersonat(?:e|ed|ing|ion)|pretending|unknown caller|vishing|smishing|phishing|suspicious|malware|stolen|lost laptop|compromised|fraud|hacked|suspicious message"
    r"|(?:lost|misplaced) (?:my |the |a )?(?:(?:work|company|office|corporate) )?(?:phone|mobile|smartphone|laptop|tablet)"
    r"|(?:gave|shared|disclosed|revealed|sent|told|read out)(?: [\w'-]+){0,5} (?:my|the|a) (?:password|passcode|otp|pin)"
    r"|(?:work|company|office|corporate) (?:phone|mobile|laptop|tablet) (?:is |went )?(?:lost|missing)"
    # "My phone is lost" concerns the device. "My phone lost Wi-Fi" does not.
    r"|(?:phone|mobile|smartphone|laptop|tablet) (?:is|was|has been|got) (?:lost|misplaced)"
    r"|(?:phone|mobile|smartphone|laptop|tablet) (?:is|was|went|has gone) missing(?=$|[.,!?]|\s+(?:since|after|from|and|yesterday|today)\b)",
    "audio": "microphone|mic|headset|audio|sound|echo|speaker|speakers|distorted|hear|muted|voice|headphones|teams call|teams meeting",
    "account": "password|sign in|sign-in|login|locked out|mfa|reset|otp|authentication|log in",
    "access": "permission|permissions|sharepoint|denied|access|repository|folder|unable to open sharepoint|github access|entitlement",
    "software": "install|installation|software|license|licence|provision|new app|need visio|request software",
    "hardware": "screen|cracked|damaged|swollen|keyboard|battery|broken|touchpad|mouse|monitor|laptop missing|flicker|printer|damaged display",
    "network": "vpn|wifi|wi-fi|internet|network|connection|website|intranet|disconnects|connected|internal site|offline",
    "search": "windows search|search index|search bar|search|wsearch|indexing",
    "performance": "slow|freezing|lag|sluggish|cpu|ram|memory|disk|storage|space|performance|hanging|freezes",
    "app": "app|application|crash|crashes|crashed|incorrect|wrong|report|excel|teams|outlook|browser|error|bug|spreadsheet|software crash|inaccurate",
}
CATEGORIES = {k: v[1] for k, v in ARTICLES.items()}
TEAMS = sorted(
    {v[0] for v in ARTICLES.values()}
    | {"Endpoint engineering", "Storage support", "Service lead"}
)
SERVICES = {
    "access": "Access to a resource",
    "software": "Software or license",
    "hardware": "Equipment request",
    "account": "Account assistance",
    "general": "Other service",
}
# Block common sensitive formats BEFORE persistence. This is not a substitute for enterprise DLP.
# Explicit assignments, key formats and labelled authentication codes. Error IDs
# are diagnostic data. Do not mistake a natural-language symptom for a value.
AUTH_LABEL = r"(?:password|passcode|pwd|secret|api[ _-]?key|access[ _-]?token|otp|pin|(?:security|verification|recovery|one[- ]time) code)"
# A colon or equals sign is a strong signal. A linking verb is also common in
# problem reports, so inspect the value before treating it as a disclosure.
SECRET = re.compile(
    rf"\b{AUTH_LABEL}\b\s*[:=]\s*\S+"
    rf"|\b{AUTH_LABEL}\s+(?:\d[ -]?){{3,10}}\b"
    r"|\b(?:the|my|your) code\s*(?:is|[:=])?\s*\d{3,10}\b"
    r"|\b\d{4,10}\s+(?:is\s+)?(?:my\s+)?(?:otp|pin|passcode)\b"
    r"|(?<!\d)(?:\d[ \-]?){12,18}\d(?!\d)"
    r"|^\d{4,10}$|\bbearer\s+[a-z0-9_\-.]+|(?:sk-|ghp_)[a-z0-9_\-]{8,}"
    r"|-----BEGIN .*PRIVATE KEY|https?://\S*[?&#]\S+",
    re.I,
)
VALUE_AFTER_LABEL = re.compile(
    rf"\b{AUTH_LABEL}\s+(?:is|was)\s+(?:(?:still|currently|now|actually|also)\s+)*(\S+)",
    re.I,
)
SYMPTOMS = set(
    """not never no correct valid being getting missing incorrect expired invalid wrong rejected locked
blocked unavailable failing broken delayed too reset compromised required forgotten lost changed
disabled expiring working stuck resetting slow pending taking arriving denied showing causing""".split()
)


# High-confidence formats and labelled identifiers. Keep ordinary diagnostic
# codes, ticket references and unlabeled short numbers available for support.
IDENTIFIER = re.compile(
    r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)"
    r"|\b\d{3}[ -]\d{2}[ -]\d{4}\b"
    r"|\b[A-Z]{5}\d{4}[A-Z]\b"
    r"|\b(?:employee|emp|staff|personnel|payroll|user|student|government|govt|national|personal|tax|voter|member|customer|my|your)[ _-]*(?:id|identifier|number|no\.?)\b"
    r"\s*(?:number|no\.?)?\s*(?:is|was)?\s*[:=#-]?\s*(?:[a-z]{1,10}[- ]?)?\d{3,}[a-z0-9-]*\b"
    r"|\b(?:aadhaa?r|adhaa?r|ssn|social security|passport|pan|driver'?s? licen[cs]e|account number)\b"
    r"\s*(?:card|number|no\.?|id)?\s*(?:is|was)?\s*[:=#-]?\s*(?:[a-z]{1,7}[- ]?)?\d{3,}[a-z0-9-]*\b"
    r"|\b(?:emp|staff)[-#]?\d{4,}\b"
    r"|\b(?:staff|employee|national|user|student|tax|govt|government|personal|my)\s+(?:id|number)\s*(?:is|was|[:=#])?\s*(?:[a-z]{1,6}[-/]?)?\d(?:[ -]?\d){4,}\b"
    r"|(?:^|\b(?:my|your|personal|employee|staff|national|government|student|user)\s+)id\b"
    r"\s*(?:number|no\.?)?\s*(?:is|was)?\s*[:=#-]?\s*(?=\S*\d)[a-z0-9-]{5,}\b"
    r"|\b(?:id number|identity number|identification number|id card no\.?)\s*(?:is|was)?\s*[:=#-]?\s*(?:[a-z]{1,7}[- ]?)?\d{3,}\b"
    r"|(?:^|\b(?:my|your)\s+)id\s*(?:is|was|[:=#])\s*[a-z-]*\d{3,}\b",
    re.I,
)

PASSWORD_ASSIGNMENT = re.compile(
    r"\b(?:password|passcode|pwd|passphrase|passwd)\b\s*(?:['’]s\s+|(?:(?:is|was)\s+|(?:=|:|->)\s*))"
    r"(?:(?:now|really|currently|still|actually|also)\s+)*(\S+)",
    re.I,
)
STRONG_TOKEN = re.compile(
    r"\b(?:changed|set|reset|updated)\s+(?:my |the )?(?:password|passphrase|passcode|pwd)\s+to\s+(?!sign\b|log\b|access\b|continue\b|unlock\b)\S+"
    r"|\b(?:password|passcode|pwd|passwd|passphrase)\s+(?:[-–—>]\s*|[\x22'“‘])\S{3,}"
    r"|\b(?:password|passcode|pwd|passwd|passphrase|otp|pin|verification code)\b"
    r".{0,38}?(?:\s|[=:])['\"‘“]?"
    r"(?=[^\s]{5,})(?=[^\s]*[A-Za-z])(?=[^\s]*\d)(?=[^\s]*[!@#$%^&*_=+?])\S+"
    r"|\b(?:password|passcode|passwd|pwd|passphrase)\s+(?=\S*[\d@#$%_&*+=])(?=\S*[a-z])\S{5,}"
    r"|\b(?:password|passphrase|passcode|pwd)\s+(?:for|to)\s+\S+\s+(?:is|was|=|:)\s*(?=\S*[\d!@#$%_&*+=])\S{4,}"
    r"|\b(?:typed|entered|used|tried|trying|using|typing|entering)\s+\S+\s+as\s+"
    r"(?:(?:my|the|a)\s+)?(?:password|passphrase|passcode|passwd|pwd|pin|otp)\b"
    r"|(?<!\S)(?=\S*[\d!@#$%_&*+=])\S+\s+as\s+(?:(?:my|the|a)\s+)?"
    r"(?:password|passphrase|passcode|passwd|pwd|pin|otp)\b"
    r"|(?=\S*[\d!@#$%_&*])\S+\s+(?:is|was)\s+my\s+(?:password|passcode|passwd|pwd|passphrase)\b"
    r"|\b(?:otp|pin|verification code|security code|passcode)\b\s*(?:(?:is|was|now|still|currently)\s+)*[:=#-]?\s*\d(?:[ -]?\d){3,9}\b",
    re.I,
)


CREDENTIAL_CONTEXT = re.compile(
    r"\b(?:log\s*in|sign\s*in|logged in|credentials?)\s*(?:with|using|as|[:=])?\s*"
    r"[\w.@+\\-]{1,100}\s*/\s*\S{3,}"
    r"|\b(?:set|changed|reset|updated)\s+(?:(?:my|the|a)\s+)?(?:password|passphrase|passcode|pwd)\s+as\s+\S+"
    r"|\b(?:password|passcode|pwd|pin)\b.{0,75}?\b(?:using|used|entered|typed|tried|trying)\s+"
    r"(?=\S*[a-z])(?=\S*[\d@#$%&*_+=])\S{4,}",
    re.I,
)
STATUS_PHRASE = re.compile(
    r"(?:about to expir(?:e|y)|\d{1,2} (?:days?|hours?|weeks?) (?:from|until|before) expir(?:y|ation)"
    r"|(?:accepted|fine)(?=$|[.,!?]|\s+(?:but|and|yet|although|now|by|on|in)\b))(?=$|[\s.,!?])",
    re.I,
)


def contains_secret(text):
    if any(
        p.search(text) for p in (SECRET, IDENTIFIER, STRONG_TOKEN, CREDENTIAL_CONTEXT)
    ):
        return True
    for match in (
        *VALUE_AFTER_LABEL.finditer(text),
        *PASSWORD_ASSIGNMENT.finditer(text),
    ):
        token = match.group(1).casefold().rstrip(".!?,")
        if STATUS_PHRASE.match(text, match.start(1)):
            continue
        if token not in SYMPTOMS:
            return True
    return False


# A plain link to a shared folder or a routine click is not a security signal.
RISKY_LINK = re.compile(
    r"\b(?:strange|unexpected|unknown|malicious|unsafe|fake|odd|untrusted|shady|dodgy)\s+(?:email|link|url|caller|attachment|sender)\b"
    r"|\b(?:clicked|opened|followed|tapped)\b.{0,45}\b(?:link|url)\b.{0,60}"
    r"\b(?:email|text message|sms|unrecognized|asked for|requested|credentials|password|otp|login page)\b",
    re.I,
)


def clean(text, minimum=1):
    text = unicodedata.normalize("NFKC", text)
    text = " ".join(
        "".join(
            c if c in "\r\n\t" or unicodedata.category(c)[0] != "C" else ""
            for c in text
        ).split()
    )
    if len(text) < minimum or len(text) > 1200:
        raise ValueError(
            "Use a short description of the issue, up to 1,200 characters."
        )
    if contains_secret(text):
        raise ValueError(
            "Remove payment card numbers, personal IDs, passwords, one-time codes, secret keys and private links. Use the approved recovery channel for identity checks."
        )
    return text


def ranked(text):
    scores = {}
    for key, pattern in WORDS.items():
        terms = re.findall(r"\b(?:" + pattern + r")\b", text.casefold())
        if terms:
            scores[key] = sum(1 + int(" " in phrase) for phrase in set(terms))
    if RISKY_LINK.search(text):
        scores["security"] = 1
    if "security" in scores:
        scores["security"] += 100
    if "audio" in scores:
        scores["audio"] += 2
    if "network" in scores and "vpn" in text.casefold():
        scores["network"] += 2
    if "access" in scores and re.search(
        r"\b(denied|permissions?|sharepoint)\b", text, re.I
    ):
        scores["access"] += 2
    if "hardware" in scores and re.search(r"\b(cracked|damaged|swollen)\b", text, re.I):
        scores["hardware"] += 4
    return sorted(scores, key=scores.get, reverse=True)[:3] or ["general"]


def classify(text):
    return ranked(text)[0]


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    category: Literal[
        "audio",
        "network",
        "access",
        "account",
        "hardware",
        "performance",
        "search",
        "software",
        "app",
        "security",
        "general",
    ]


class Advice(TypedDict, total=False):
    text: str
    follow: str
    previous: str
    candidates: list[str]
    category: str
    engine: str
    article: dict
    response: dict


def assistant(advisor):
    def route(s):
        choices = ranked(s["text"])
        chosen = choices[0]
        engine = "Local routing"
        if s.get("follow"):
            # Preserve the article whose question the employee actually answered.
            # A hint can only select a detected topic and cannot downgrade a sensitive one.
            if s.get("previous") in choices and chosen not in (
                "security",
                "hardware",
                "account",
            ):
                chosen = s["previous"]
            return {
                "category": chosen,
                "candidates": choices,
                "engine": "Article follow-up",
            }
        # Only category IDs from a closed vocabulary cross the optional model boundary.
        if (
            advisor.enabled
            and len(choices) > 1
            and chosen not in ("security", "hardware", "account")
        ):
            try:
                reply, _ = advisor.call(
                    "Choose one of the supplied IT support categories in order of relevance. No tool or permission decisions.",
                    {"ranked_categories": choices},
                    Choice,
                )
                if reply.category in choices:
                    chosen = reply.category
                    engine = "Model-assisted routing"
            except Exception:
                engine = "Local fallback"
        return {"category": chosen, "candidates": choices, "engine": engine}

    def retrieve(s):
        k = s["category"]
        team, title, q, yes, no = ARTICLES[k]
        return {
            "article": {
                "team": team,
                "title": title,
                "question": q,
                "yes": yes,
                "no": no,
                "ref": "HELP-" + k.upper(),
            }
        }

    def respond(s):
        a = s["article"]
        answer = s.get("follow", "")
        reply = (
            a.get(answer)
            if answer in ("yes", "no")
            else a["yes"]
            if s["category"] == "security"
            else "This may require an IT check. You can open a ticket immediately or answer one optional question."
        )
        return {
            "response": {
                "category": s["category"],
                "title": a["title"],
                "team": a["team"],
                "reference": a["ref"],
                "engine": s["engine"],
                "asked": a["question"],
                "question": a["question"]
                if not answer and s["category"] != "security"
                else "",
                "advice": reply,
                "answer": answer,
                "requires_request": (s["category"] == "access" and answer == "no")
                or (s["category"] == "software" and answer == "yes"),
            }
        }

    graph = StateGraph(Advice)
    for name, fn in [("route", route), ("retrieve", retrieve), ("respond", respond)]:
        graph.add_node(name, fn)
    for a, b in [
        (START, "route"),
        ("route", "retrieve"),
        ("retrieve", "respond"),
        ("respond", END),
    ]:
        graph.add_edge(a, b)
    return graph.compile()
