"""信息来源目录与获取能力。

来源目录是领域热点设计中的 20 个来源的单一描述。它只描述来源身份、
分层和建议的获取方式，不把具体 URL、账号或抓取凭据写死；这些由配置
和外部数据获取方提供。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceDefinition:
    id: str
    name: str
    tier: int
    kind: str
    home: str = ""
    adapter: str = "external"
    note: str = ""
    internal: bool = False


SOURCE_CATALOG = (
    SourceDefinition("arxiv", "arXiv（cs.AI、cs.CL、cs.LG、cs.CV）", 1, "paper", "https://arxiv.org/", "arxiv"),
    SourceDefinition("openreview", "OpenReview", 1, "paper", "https://openreview.net/", "openreview", "按 venue 或关键词配置"),
    SourceDefinition("nature-science", "Nature 与 Science", 1, "paper", "https://www.nature.com/", "rss", "需配置公开 RSS 或外部交付"),
    SourceDefinition("huggingface", "Hugging Face（Daily Papers、模型发布）", 1, "official", "https://huggingface.co/papers", "huggingface", "Daily Papers 可用公开 API"),
    SourceDefinition("openai", "OpenAI", 1, "official", "https://openai.com/news/", "rss", "需配置公开 feed"),
    SourceDefinition("anthropic", "Anthropic", 1, "official", "https://www.anthropic.com/news", "rss", "需配置公开 feed"),
    SourceDefinition("deepmind", "Google DeepMind", 1, "official", "https://deepmind.google/discover/blog/", "rss", "需配置公开 feed"),
    SourceDefinition("meta-ai", "Meta AI", 1, "official", "https://ai.meta.com/blog/", "rss", "需配置公开 feed"),
    SourceDefinition("cn-labs", "国内头部模型官方（DeepSeek、通义千问、智谱、月之暗面、字节 Seed）", 1, "official", "", "external", "按各家官网或官方账号"),
    SourceDefinition("mit-tr", "MIT Technology Review", 2, "media", "https://www.technologyreview.com/", "rss", "付费内容只保存公开摘要"),
    SourceDefinition("reuters", "Reuters 科技", 2, "media", "https://www.reuters.com/technology/", "external", "遵守订阅与转载条款"),
    SourceDefinition("quanta", "Quanta Magazine", 2, "media", "https://www.quantamagazine.org/", "rss", "数学、物理类突破报道"),
    SourceDefinition("jiqizhixin", "机器之心", 2, "media", "https://www.jiqizhixin.com/", "rss", "需确认公开 feed"),
    SourceDefinition("hn", "Hacker News", 3, "community", "https://news.ycombinator.com/", "rss"),
    SourceDefinition("reddit", "Reddit（r/MachineLearning、r/LocalLLaMA）", 3, "community", "https://www.reddit.com/r/MachineLearning/", "reddit", "需遵守 API 限制"),
    SourceDefinition("zhihu", "知乎 AI 话题", 3, "community", "https://www.zhihu.com/", "external", "优先使用用户或外部数据获取方交付"),
    SourceDefinition("x-researchers", "X 研究者账号", 3, "community", "https://x.com/", "external", "接口费用和权限由数据获取方评估"),
    SourceDefinition("math-community", "MathOverflow 与 Lean 社区", 3, "community", "https://mathoverflow.net/", "rss", "形式化验证类话题的质疑与讨论"),
    SourceDefinition("lmarena", "LMArena 排行榜", 4, "leaderboard", "https://lmarena.ai/", "http", "需配置公开页面或外部交付"),
    SourceDefinition("github", "GitHub 项目增长（复用日报）", 4, "repo", "", "internal", "eeeyse 内部生成", True),
)

CATALOG_BY_ID = {s.id: s for s in SOURCE_CATALOG}


def default_hot_sources() -> list[tuple]:
    """返回 hot.py 兼容的元组，避免热点来源清单与采集目录分叉。"""
    return [(s.id, s.name, s.tier, s.kind, s.home, s.note, int(s.internal)) for s in SOURCE_CATALOG]
