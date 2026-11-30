"""Finding skills in text (job descriptions, profiles, AI output).

A "vocabulary" is the list of skill names we know about: a built-in list + every role
playbook's keyword bank + every skill in the user's profile. We search text for those
names using whole-word matching, so "Java" does not match inside "JavaScript".
"""
import re
from collections import Counter

# Different spellings that mean the same skill -> one canonical name
ALIASES = {
    "js": "javascript", "ts": "typescript", "postgres": "postgresql", "k8s": "kubernetes",
    "nodejs": "node.js", "node js": "node.js", "reactjs": "react", "react.js": "react",
    "golang": "go (golang)", "amazon web services": "aws", "gcp": "google cloud",
    "google cloud platform": "google cloud", "ms excel": "excel", "microsoft excel": "excel",
    "advanced excel": "excel", "power-bi": "power bi", "powerbi": "power bi", "ci/cd": "ci/cd",
    "ml": "machine learning", "rest api": "rest apis", "restful apis": "rest apis", "restful": "rest apis",
    "google ads": "google ads", "adwords": "google ads", "ga4": "google analytics",
    "sap s4hana": "sap s/4hana", "s/4hana": "sap s/4hana", "s4hana": "sap s/4hana",
    "ms sql": "sql server", "mssql": "sql server", "c sharp": "c#", "dotnet": ".net",
    "unit tests": "unit testing", "sklearn": "scikit-learn", "springboot": "spring boot",
    "argocd": "argo cd", "lwc": "lightning web components", "huggingface": "hugging face", "tailwindcss": "tailwind",
    "pentesting": "penetration testing", "pen testing": "penetration testing", "jetpack": "jetpack compose",
    "unreal": "unreal engine", "genai": "generative ai", "gen ai": "generative ai", "k8": "kubernetes",
    "embedded linux": "linux kernel", "power bi desktop": "power bi", "selenium webdriver": "selenium",
}

# Common skills across the bundled playbooks (lowercase). Profile + playbook skills are added on top.
BUILTIN_SKILLS = [
    # software
    "python", "java", "javascript", "typescript", "c++", "c#", ".net", "go (golang)", "rust", "kotlin", "swift",
    "php", "ruby", "scala", "sql", "html", "css", "react", "angular", "vue", "next.js", "node.js", "express",
    "django", "flask", "fastapi", "spring", "spring boot", "hibernate", "graphql", "rest apis", "grpc",
    "microservices", "aws", "azure", "google cloud", "docker", "kubernetes", "terraform", "ansible",
    "jenkins", "github actions", "ci/cd", "linux", "git", "postgresql", "mysql", "mongodb", "redis",
    "elasticsearch", "kafka", "rabbitmq", "dynamodb", "sql server", "oracle", "sqlite", "pytest", "junit",
    "selenium", "unit testing", "system design", "data structures", "algorithms", "agile", "scrum",
    "jira", "aws lambda", "serverless", "android", "ios", "flutter", "react native",
    # data
    "excel", "power bi", "tableau", "looker", "pandas", "numpy", "scikit-learn", "machine learning",
    "deep learning", "statistics", "r programming", "spark", "pyspark", "hadoop", "airflow", "dbt",
    "snowflake", "bigquery", "redshift", "etl", "data modeling", "data visualization", "a/b testing",
    "google analytics", "tensorflow", "pytorch", "nlp", "llm",
    # sap
    "sap", "sap s/4hana", "sap ecc", "sap fico", "sap mm", "sap sd", "sap pp", "sap abap", "sap basis",
    "sap hana", "sap fiori", "sap bw", "sap successfactors", "sap ariba", "idoc", "bapi", "lsmw",
    "sap activate", "asap methodology", "end-to-end implementation", "support project",
    # marketing
    "seo", "sem", "google ads", "meta ads", "facebook ads", "social media marketing", "content marketing",
    "email marketing", "hubspot", "mailchimp", "wordpress", "canva", "copywriting", "ppc",
    "marketing automation", "semrush", "ahrefs", "google tag manager", "conversion rate optimization",
    "influencer marketing", "performance marketing",
    # sales / business
    "b2b sales", "b2c sales", "lead generation", "cold calling", "salesforce", "crm", "zoho crm",
    "negotiation", "account management", "business development", "inside sales", "pipeline management",
    "client relationship management", "market research", "presentation skills", "saas sales",
    # general
    "communication", "ms office", "powerpoint", "project management", "problem solving", "teamwork",
    # frontend
    "redux", "tailwind", "webpack", "vite", "jest", "cypress", "playwright", "sass", "jquery", "bootstrap", "svelte",
    "accessibility", "responsive design", "web performance",
    # mobile
    "swiftui", "jetpack compose", "android sdk", "xcode", "objective-c", "dart", "firebase", "mvvm", "kotlin coroutines",
    # devops / cloud
    "helm", "argo cd", "openshift", "nginx", "bash", "powershell", "cloudformation", "pulumi", "istio", "prometheus",
    "grafana", "datadog", "new relic", "splunk", "elk", "gitlab ci", "azure devops", "observability", "sre",
    "load balancing", "azure functions",
    # data engineering
    "databricks", "delta lake", "kinesis", "aws glue", "azure data factory", "informatica", "talend", "ssis",
    "data warehousing", "hive", "presto", "trino", "flink", "data pipelines",
    # ML / AI
    "rag", "langchain", "hugging face", "transformers", "computer vision", "opencv", "mlops", "mlflow", "kubeflow",
    "keras", "xgboost", "prompt engineering", "vector databases", "fine-tuning", "generative ai", "reinforcement learning",
    "llamaindex", "openai api",
    # QA
    "appium", "testng", "rest assured", "jmeter", "manual testing", "test automation", "api testing", "regression testing",
    "cucumber", "bdd", "katalon", "loadrunner", "performance testing",
    # security
    "penetration testing", "burp suite", "owasp", "siem", "iam", "vulnerability assessment", "nmap", "wireshark",
    "metasploit", "iso 27001", "threat modeling", "incident response", "network security", "cloud security", "cryptography",
    # embedded
    "embedded c", "rtos", "freertos", "microcontrollers", "stm32", "arduino", "raspberry pi", "linux kernel",
    "device drivers", "yocto", "can bus", "verilog", "vhdl", "fpga", "autosar", "i2c", "uart",
    # games / blockchain
    "unity", "unreal engine", "godot", "opengl", "directx", "vulkan", "solidity", "ethereum", "web3", "smart contracts",
    "hardhat", "solana",
    # CRM / platforms
    "apex", "lightning web components", "soql", "servicenow", "dynamics 365", "power apps", "power automate",
    # databases / IT
    "pl/sql", "t-sql", "mariadb", "cassandra", "neo4j", "database administration", "performance tuning",
    "backup and recovery", "windows server", "active directory", "vmware", "tcp/ip", "ccna", "itil",
    # support / design
    "zendesk", "freshdesk", "root cause analysis", "incident management", "figma", "adobe xd", "user research",
    "wireframing", "design systems", "usability testing", "interaction design",
]


ACRONYMS = {"aws", "sql", "seo", "sem", "ppc", "crm", "etl", "nlp", "llm", "css", "html", "sap", "ecc",
             "fico", "mm", "sd", "pp", "abap", "bw", "hana", "idoc", "bapi", "lsmw", "asap", "ios", "rest",
             "apis", "b2b", "b2c", "saas", "ms", "ci/cd", "grpc", "dbt", "a/b", "r", "ga4", "s/4hana"}


SPECIAL_NAMES = {
    "javascript": "JavaScript", "typescript": "TypeScript", "graphql": "GraphQL", "postgresql": "PostgreSQL",
    "mysql": "MySQL", "mongodb": "MongoDB", "node.js": "Node.js", "next.js": "Next.js", "github actions": "GitHub Actions",
    "go (golang)": "Go", "pytorch": "PyTorch", "tensorflow": "TensorFlow", "hubspot": "HubSpot", "wordpress": "WordPress",
    "pyspark": "PySpark", "bigquery": "BigQuery", "dynamodb": "DynamoDB", "numpy": "NumPy", "semrush": "SEMrush",
    "fastapi": "FastAPI", "sql server": "SQL Server", "ios": "iOS", "rabbitmq": "RabbitMQ", "a/b testing": "A/B testing",
    "zoho crm": "Zoho CRM", "ms office": "MS Office", "powerpoint": "PowerPoint", "sap s/4hana": "SAP S/4HANA",
    "ci/cd": "CI/CD", "llm": "LLMs", "r programming": "R", "scikit-learn": "scikit-learn", "aws lambda": "AWS Lambda",
}


def pretty(term: str) -> str:
    """'sap fico' -> 'SAP FICO', 'rest apis' -> 'REST APIs', 'power bi' -> 'Power BI'."""
    if term in SPECIAL_NAMES:
        return SPECIAL_NAMES[term]
    words = []
    for w in term.split(" "):
        if w == "apis":
            words.append("APIs")
        elif w in ACRONYMS or w == "bi":
            words.append(w.upper())
        elif w[:1].isalpha():
            words.append(w[0].upper() + w[1:])
        else:
            words.append(w)
    return " ".join(words)


def norm(term: str) -> str:
    """Canonical lowercase form of a skill name."""
    t = re.sub(r"\s+", " ", str(term).strip().lower())
    return ALIASES.get(t, t)


def _pattern(surface: str) -> str:
    # Whole-word match that also works for names like "c++", "c#", ".net", "node.js"
    return r"(?<![a-z0-9+#])" + re.escape(surface) + r"(?![a-z0-9+#])"


class Vocabulary:
    """A set of known skills that can be searched for in text."""

    def __init__(self, extra_terms=()):
        self.display: dict[str, str] = {}    # canonical -> nice name for showing
        for t in BUILTIN_SKILLS:
            self.add(t)
        for t in extra_terms:
            self.add(t)

    def add(self, term: str, display: str | None = None) -> None:
        term = str(term or "").strip()
        if not term or len(term) > 60:
            return
        key = norm(term)
        if display:                       # the user's own spelling always wins ("PostgreSQL")
            self.display[key] = display
        elif key not in self.display:
            self.display[key] = pretty(term) if term == term.lower() else term
        self._regex = None

    def name(self, key: str) -> str:
        return self.display.get(norm(key), key)

    def _compiled(self) -> list[tuple[str, str, re.Pattern]]:
        """(spelling, canonical name, pattern) for every spelling we search for, longest first."""
        if getattr(self, "_regex", None) is None:
            surfaces: dict[str, str] = {k: k for k in self.display}
            for alias, canonical in ALIASES.items():
                if canonical in self.display:
                    surfaces[alias] = canonical
            # Longest first so "spring boot" wins over "spring"
            self._regex = [(s, surfaces[s], re.compile(_pattern(s))) for s in sorted(surfaces, key=len, reverse=True)]
        return self._regex

    def find(self, text: str) -> Counter:
        """Count each known skill in the text. Keys are canonical names."""
        counts: Counter = Counter()
        if not text:
            return counts
        low = text.lower()
        for surface, canonical, pattern in self._compiled():
            if surface not in low:          # fast check first; the regex only runs when the word is there
                continue
            hits = len(pattern.findall(low))
            if hits:
                counts[canonical] += hits
                # Blank out what we matched so "spring" isn't counted again inside "spring boot"
                low = pattern.sub(lambda m: " " * len(m.group()), low)
        return counts


def profile_skill_list(profile: dict) -> list[str]:
    """Every skill the user listed in the skills section (in their own spelling)."""
    skills = profile.get("skills") or {}
    out: list[str] = []
    groups = skills.values() if isinstance(skills, dict) else [skills]
    for group in groups:
        for s in group or []:
            if str(s).strip():
                out.append(str(s).strip())
    for p in profile.get("projects") or []:
        out.extend(str(t) for t in (p.get("tools") or []))
    return out


def profile_text(profile: dict) -> str:
    """All the factual text in the profile, used to check what the user really has."""
    parts = [str(profile.get("headline") or "")]
    for e in profile.get("experience") or []:
        parts += [str(e.get("title") or ""), *[str(b) for b in e.get("bullets") or []]]
    for p in profile.get("projects") or []:
        parts += [str(p.get("name") or ""), str(p.get("description") or ""),
                  *[str(t) for t in p.get("tools") or []], *[str(b) for b in p.get("bullets") or []]]
    for c in profile.get("certifications") or []:
        parts.append(str(c.get("name") if isinstance(c, dict) else c))
    for e in profile.get("education") or []:
        parts.append(str(e.get("degree") or ""))
    parts += profile_skill_list(profile)
    return "\n".join(parts)


def build_vocabulary(profile: dict | None = None, playbooks: list[dict] | None = None) -> Vocabulary:
    vocab = Vocabulary()
    for pb in playbooks or []:
        for t in pb.get("keyword_bank") or []:
            vocab.add(t)
    if profile:
        for s in profile_skill_list(profile):
            vocab.add(s, display=s)
    return vocab


def profile_skill_set(profile: dict, vocab: Vocabulary) -> set[str]:
    """Canonical names of every skill that appears anywhere in the profile (cached per vocabulary)."""
    text = profile_text(profile)
    cache = vocab.__dict__.setdefault("_have_cache", {})
    if text not in cache:
        have = {norm(s) for s in profile_skill_list(profile)}
        have |= set(vocab.find(text))
        cache[text] = have
    return set(cache[text])
