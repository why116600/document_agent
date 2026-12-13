"""知识图谱检索节点：把用户会话里的事实需求翻译成对远程知识图谱的一次只读检索。

它在 agent 里的位置是 ``intent → summary → retrieve →（knowledge）→ 本节点 → retrieve``：
``retrieve`` 节点用大模型决定"用哪个工具、查什么"（写入 ``retrieve_target`` / ``retrieve_params``），
本节点负责把这次查询真正落到知识图谱上，把证据写回 ``retrieved_content``。

检索过程由用户会话决定
----------------------
单个固定查询串无法覆盖"甲和乙什么关系""这位创始人的公司有哪些产品"这类需求，所以本节点
先让大模型结合**用户会话 + 检索目标 + 图谱概况**产出一份 :class:`KGSearchPlan`（关键词、
待定位实体、语义问句、展开跳数、读回几段原文），再按计划执行协议 §11 的最小闭环：

1. ``status``   自检，三项不全绿就报错退出（不消耗模型调用，``probe_llm=False``）
2. ``schema``   读图谱概况，作为规划上下文
3. ``keywords`` + ``semantic``  两路并发召回实体/关系/分块/文档
4. ``resolve``  把用户原话里的说法（含别名）对齐到图谱实体
5. ``traverse`` 从命中实体取 1~2 跳子图，补齐关系网与提及它的原文分块
6. ``paths``    两个实体之间查最短关系链（"他们怎么连上的"）
7. ``bodies``   批量读回分块原文作为写作证据

结果写入 ``retrieved_content``（list[str]，与其它检索工具的内容累加、按行去重），
每条都带 ``【实体】/【关系】/【分块】/【原文】/【路径】/【文档】`` 前缀，方便写作节点直接引用。
全过程只读，不修改图谱。

错误处理
--------
检索过程中出现任何异常（服务未就绪、Neo4j 不可用、鉴权失败、超时……）都**立即返回**，
把原因写进 ``error`` 字段并置 ``state="error"``，不返回半成品结果。
唯一的例外是"实体/端点不存在"（图谱里没有这个名字），按"没检索到"处理并跳过，
因为它不代表检索失败。

引用必须是完整文档名
------------------
图谱里的 ``Document.title`` 常常是省略过的标题，分块的 ``document_title`` 甚至只是
“附件1”这类章节名，拿它们当引用会把文档名写错。因此：

* 文档一律按 ``path`` 里的**完整文件名（含扩展名）**渲染，分块/原文也按所属文档的完整名标注；
* 结果里额外给一行 ``【可引用文档】``，把本次可引用的完整文档名一次列清；
* 检索同时把 ``[{id, full_name, title, path}]`` 写进 ``state["document_citations"]``，
  写作节点据此在保存前把模型写出的简称引用补全成完整名称（见 ``retrieved_context``）。

用法
----
.. code-block:: python

    from document_agent.retrieve_tool.remote_kg_tool import RemoteKGTool
    from kg_retrieve_node import create_kg_retrieve_node

    kg_tool = RemoteKGTool("http://127.0.0.1:8000")
    kg_node = create_kg_retrieve_node(llm, kg_tool)
    state = kg_node(state)
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import re
import unicodedata
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field

from agent_core import AgentState, get_last_user_text
from scope_contract import is_grounded, normalize_span
from structured_invoke import llm_model_invoke, llm_model_invoke_detailed
from document_agent.retrieve_tool.remote_kg_tool import (
    RemoteKGError,
    RemoteKGNotFoundError,
    RemoteKGTool,
)

# ---- 结果规模与上下文预算（在协议 §2.4 的上限之内，按写作提示词的体量再收紧） ----
MAX_TOTAL_CHARS = 12000  # 本次检索写入 retrieved_content 的总字符预算
MAX_KEYWORD_QUERIES = 3  # 计划里最多采纳几条关键词检索串
KEYWORD_CHANNEL_LIMIT = 5  # 每条检索串在实体/分块/文档三个通道各自的条数
SEMANTIC_ENTITY_LIMIT = 8
SEMANTIC_RELATION_LIMIT = 8
MAX_TRAVERSE_STARTS = 3  # 最多从几个实体出发取子图
TRAVERSE_NODE_LIMIT = 80
TRAVERSE_EDGE_LIMIT = 150
PATH_MAX_DEPTH = 3
PATH_LIMIT = 2
MAX_ENTITIES = 12  # 结果里最多展示多少个实体
MAX_CHUNKS = 10  # 结果里最多展示多少个分块
MAX_DOCUMENTS = 3  # 结果里最多展示多少个文档
MAX_BODY_CHUNKS = 6  # 最多读回几段原文（计划里的 max_chunks 也在此区间内）
MAX_DOC_NAME_LOOKUPS = 8  # 最多回查几个文档节点以补全"完整文档名"
MAX_CITATION_DOCS = 20  # 结果里最多列出几个可引用文档名
BODY_CHARS_RANGE = (200, 3000)
CONVERSATION_TURNS = 6  # 规划时回看最近几条消息
CONVERSATION_CHARS = 2000
RESOLVE_TEXT_MAX = 19000  # 协议 §10 的 text 上限是 20000，留一点余量

# 中文实体在长文本中做边界判断时允许的前后连接词/泛化尾巴。
_ENTITY_PREV_OK = frozenset("见据按依用由在对从把将向给为是和与及或的等各该本相有无未已")
_ENTITY_NEXT_TAILS = (
    "的", "资料", "记录", "内容", "信息", "文件", "数据", "情况", "要求", "规则",
    "说明", "报告", "文档", "材料", "附件", "原文", "正文", "相关", "等", "及",
    "和", "与", "或", "可", "应", "须", "需", "是", "为", "有", "无", "不", "未",
    "已", "将", "把", "被", "由", "在", "对", "从", "中", "里", "内",
    "借用", "使用", "申请", "归还", "审批", "检查", "巡检", "制度", "办法", "流程",
    "标准",
)

# 关系类型的中文标签，用于把路径/边渲染成人能读的样子
_EDGE_LABELS = {
    "HAS_CHUNK": "包含分块",
    "NEXT": "下一段",
    "MENTIONS": "提及",
}

# 实体消歧的 match 字段（协议 §10）到中文的映射
_MATCH_LABELS = {
    "exact": "精确命中",
    "alias": "别名命中",
    "contains": "包含命中",
    "fuzzy": "模糊命中",
    "embedding": "向量命中",
}


class KGRetrievalError(RuntimeError):
    """检索流程内部的确定性失败（例如服务未就绪），其消息可直接写进 error 字段。"""


class KGConstraintError(KGRetrievalError):
    """用户显式检索约束无法解析、存在歧义或无法唯一执行。"""


class KGExplicitConstraint(BaseModel):
    """LLM 从用户原始需求中解析出的一条显式检索约束。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["identifier", "entity", "document"] = Field(
        description="约束对象类型：代码型标识、中文实体、文档名。"
    )
    value: str = Field(
        description="实际约束对象；identifier 保留原标识，entity 保留实体名，document 保留文档名。"
    )
    effect: Literal["required", "allow_only", "exclude"] = Field(
        description=(
            "required=必须命中但允许其他结果；allow_only=只能使用指定对象，"
            "命中后还要过滤其他证据；exclude=禁止使用，用于排除检索结果。"
        )
    )
    value_span: str = Field(
        description="约束对象在用户原话中的具体表达，必须是 evidence_span 的子串。"
    )
    evidence_span: str = Field(
        description="模型判断该约束成立的原文依据，必须逐字出现在用户原始输入中。"
    )
    status: Literal["resolved", "ambiguous", "unresolved"] = Field(
        description="解析状态；只有 resolved 才允许进入强制校验。"
    )


class KGRetrievalTopic(BaseModel):
    """普通检索主题；只用于扩大召回，不参与强制存在性验证。"""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(description="普通检索主题，可以是模型对用户表达的合理归纳。")
    evidence_span: str = Field(
        description="该主题对应的用户原文依据，必须逐字出现在用户原始输入中。"
    )


class KGConstraintParseResult(BaseModel):
    """LLM 对用户原始需求的显式约束解析结果。"""

    model_config = ConfigDict(extra="forbid")

    constraints: List[KGExplicitConstraint] = Field(
        description="用户明确要求必须命中、只能使用或禁止使用的对象；普通主题不要放这里。"
    )
    retrieval_topics: List[KGRetrievalTopic] = Field(
        description="仅用于检索的普通主题及其原文依据，不参与强制存在性验证。"
    )
    needs_clarification: bool = Field(
        description="约束对象或语义无法可靠确定时为 true。"
    )
    clarification_reason: Optional[str] = Field(
        default=None,
        description="需要澄清时给用户看的原因；不需要澄清时为 null。",
    )


class KGSearchPlan(BaseModel):
    """知识图谱检索计划：由大模型根据用户会话决定"怎么查"，本地只做范围裁剪。"""

    focus: str = Field(
        default="",
        description="这次检索要拿到的核心信息，一句话概括（用于结果抬头与排查，不复述用户原话）。",
    )
    keywords: List[str] = Field(
        default_factory=list,
        description=(
            "2~3 条互补的关键词检索串。只写实体名、职能、术语、动作词，用空格分隔；"
            "不要整句、不要标点，例如 '张三 任职'、'安全生产 责任人'。"
        ),
    )
    entities: List[str] = Field(
        default_factory=list,
        description=(
            "用于补充知识图谱召回和图遍历的实体候选（对话里出现的人物、组织、产品、部门等）。"
            "不要把拟生成的文档标题、标题派生词、普通主题词或版本号当作必须命中的实体。"
            "这些候选只影响检索召回，不决定任务是否允许生成；用户显式要求的标识由程序单独校验。"
        ),
    )
    entity_types: List[str] = Field(
        default_factory=list,
        description="限定实体类型，只能从给定的实体类型列表里选；不确定时留空表示不限类型。",
    )
    semantic_query: str = Field(
        default="",
        description="语义检索用的一句自然语言问句，例如 '谁负责安全生产管理'、'这家公司的创始人是谁'。",
    )
    traverse_depth: int = Field(
        default=1,
        description=(
            "命中实体的展开跳数：0=只看实体本身不展开；1=取一跳关系与原文证据（默认）；"
            "2=需要看两跳关系网（如'甲和乙是怎么联系上的'）时才用。"
        ),
    )
    max_chunks: int = Field(
        default=4,
        description="最多读回几段分块原文作为写作证据，1~6；只要事实不要原文时给 1~2。",
    )
    body_chars: int = Field(
        default=1500,
        description="每段原文的字符上限，200~3000；需要完整表述时给大一些。",
    )
    reason: str = Field(
        default="",
        description="简述检索思路：为什么选这些关键词/实体、为什么这样展开。",
    )


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _clamp(value: Any, low: int, high: int, default: int) -> int:
    """把模型给出的数字裁剪到合法区间；不是数字时用默认值。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = int(value)
    return max(low, min(high, number))


def _clip(text: Any, limit: int) -> str:
    """压缩空白并截断到指定字数（超出补省略号）。"""
    content = " ".join(str(text or "").split())
    if len(content) <= limit:
        return content
    return content[: limit - 1].rstrip() + "…"


def _file_name_of(path: Any) -> str:
    """从文档路径里取出完整文件名（含扩展名），兼容 ``/`` 与 ``\\`` 分隔。"""
    text = str(path or "").strip().replace("\\", "/")
    if not text:
        return ""
    return text.rsplit("/", 1)[-1].strip()


def _clean_list(values: Optional[Sequence[Any]], limit: int) -> List[str]:
    """去空白、去重、限量地规整字符串列表。"""
    result: List[str] = []
    for raw in values or []:
        text = str(raw or "").strip()
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return result


def _schema_brief(schema: Dict[str, Any]) -> str:
    """把 /retrieval/schema 的响应压成几行给大模型看的图谱概况。"""
    labels = [
        f"{item.get('label')}({item.get('count')})"
        for item in (schema.get("labels") or [])
        if isinstance(item, dict) and item.get("label")
    ]
    relations = [
        f"{item.get('type')}({item.get('count')})"
        for item in (schema.get("relationship_types") or [])
        if isinstance(item, dict) and item.get("type")
    ]
    entity_types = [str(item) for item in (schema.get("entity_types") or []) if str(item).strip()]
    search = schema.get("search") or {}
    if search.get("embedding_enabled"):
        semantic_mode = f"向量精排已开启（{search.get('embedding_model') or '未标注模型'}）"
    else:
        semantic_mode = "仅字面相似度（lexical，同义改写不敏感）"
    return "\n".join(
        [
            f"- 节点：{'、'.join(labels) if labels else '（图谱为空）'}",
            f"- 关系：{'、'.join(relations) if relations else '（图谱为空）'}",
            f"- 实体类型：{'、'.join(entity_types) if entity_types else '（未配置）'}",
            f"- 语义检索：{semantic_mode}",
        ]
    )


def _role_of(message: Any) -> str:
    """兼容 dict 与 langchain 消息对象，取角色名。"""
    if isinstance(message, dict):
        role = str(message.get("role") or "user")
    else:
        role = str(getattr(message, "type", "") or getattr(message, "role", "") or "user")
    mapping = {"human": "用户", "ai": "助手", "system": "系统", "user": "用户", "assistant": "助手"}
    return mapping.get(role.lower(), role)


def _content_of(message: Any) -> str:
    """兼容 dict 与 langchain 消息对象，取正文。"""
    if isinstance(message, dict):
        content = message.get("content")
    else:
        content = getattr(message, "content", "")
    if isinstance(content, list):  # 多模态消息：只取文本分片
        content = " ".join(
            str(part.get("text") or "") if isinstance(part, dict) else str(part)
            for part in content
        )
    return str(content or "").strip()


def _conversation_text(messages: Sequence[Any]) -> str:
    """把最近几条会话消息拼成规划上下文，避免把整段历史都塞给模型。"""
    turns: List[str] = []
    for message in list(messages or [])[-CONVERSATION_TURNS:]:
        content = _content_of(message)
        if content:
            turns.append(f"{_role_of(message)}：{_clip(content, 600)}")
    return _clip("\n".join(turns), CONVERSATION_CHARS) or "（无会话内容）"


# ---------------------------------------------------------------------------
# 规划：让大模型按用户会话决定检索过程
# ---------------------------------------------------------------------------


def build_kg_plan_prompt(
    *,
    target: str,
    conversation: str,
    schema_brief: str,
    entity_types: Sequence[str],
    user_intent: str,
    retrieval_topics: Sequence[str] = (),
) -> str:
    """构建检索规划提示词：说清图谱能查什么，再要求模型给出可执行的检索计划。"""
    if user_intent == "rewrite":
        task_mode = "改写已有文档（检索重点通常是参考依据、规范条款、可比数据）"
    else:
        task_mode = "全新撰写文档（检索重点是事实、定义、数据、流程）"
    types_hint = "、".join(entity_types) if entity_types else "（图谱未配置实体类型，留空即可）"
    topics = [str(item).strip() for item in retrieval_topics if str(item).strip()]
    topics_section = (
        "【普通检索主题】（仅用于扩大召回，不是强制约束）\n"
        + "、".join(topics)
        + "\n\n"
        if topics
        else ""
    )
    return (
        "你是文档写作助手的知识图谱检索规划器。图谱是只读的，包含三类节点："
        "Document（文档）、Chunk（文档分块原文）、Entity（实体：人物/组织/地点/产品/事件/概念等）；"
        "关系有四类：HAS_CHUNK（文档→分块）、NEXT（分块→下一段）、MENTIONS（分块→实体）、"
        "RELATES（实体→实体，带关系类型与描述）。\n\n"
        f"【任务模式】{task_mode}\n\n"
        f"【用户会话】\n{conversation}\n\n"
        f"【本次检索目标】（上层规划给出的查询意图）\n{target}\n\n"
        f"{topics_section}"
        f"【图谱概况】\n{schema_brief}\n\n"
        "【可用检索方式】\n"
        "1. keywords：关键词检索，按空格与中英文标点切词，分别在实体名、分块正文、文档标题里匹配；已知专有名词时最有效。\n"
        "2. semantic：语义检索，用一句自然语言描述要什么，返回相关实体与关系；不确定对方怎么措辞时用它。\n"
        "3. resolve：把用户原话里的说法（含别名）对齐到图谱里的实体。\n"
        "4. traverse：从实体出发取 k 跳子图，拿到它的关系网，以及提及它的原文分块。\n"
        "5. paths：查两个实体之间的最短关系链（谁和谁怎么连上的）。\n\n"
        "【规划要求】\n"
        f"1. keywords 给 2~{MAX_KEYWORD_QUERIES} 条互补的检索串，只写实体名/职能/术语/动作词，用空格分隔，不要整句、不要标点。\n"
        "2. entities 列出有助于知识图谱检索和图遍历的实体候选（对话中出现的人物、组织、产品、部门等）；"
        "没提到具体实体就留空，不要臆造。不要将拟生成文档的标题、标题派生词、普通主题词或版本号"
        "当作必须命中的实体；entities 只影响检索召回，不决定任务是否允许生成。\n"
        f"3. entity_types 只能从这些类型里选：{types_hint}；不确定就留空表示不限。\n"
        "4. semantic_query 写一句自然语言问句；与 keywords 角度互补，不要照抄 keywords。\n"
        "5. traverse_depth：只要事实/原文证据填 1；只想知道实体本身填 0；"
        "需要看两跳关系网（如'甲和乙什么关系'）填 2。\n"
        "6. max_chunks 与 body_chars 控制读回多少原文证据：够写作用即可，不要贪多。\n"
        "7. focus 一行说明这次要拿到的信息；reason 简述思路。\n"
    )


def fallback_plan(
    target: str,
    retrieval_topics: Sequence[str] = (),
) -> KGSearchPlan:
    """大模型不可用或解析失败时的确定性兜底：直接拿检索目标做关键词与语义查询。"""
    topics = [str(item).strip() for item in retrieval_topics if str(item).strip()]
    return KGSearchPlan(
        focus=target,
        keywords=topics[:MAX_KEYWORD_QUERIES] or [target],
        entities=[],
        entity_types=[],
        semantic_query=target,
        traverse_depth=1,
        max_chunks=4,
        body_chars=1500,
        reason="大模型规划不可用，按检索目标/普通主题直接做关键词+语义检索并展开一跳",
    )


def plan_search(
    llm: Any,
    *,
    target: str,
    conversation: str,
    schema: Dict[str, Any],
    user_intent: str,
    retrieval_topics: Sequence[str] = (),
) -> KGSearchPlan:
    """产出并规整检索计划；规划失败时退回兜底计划（不当作检索失败）。"""
    if llm is None:
        return fallback_plan(target, retrieval_topics)

    entity_types = [str(item) for item in (schema.get("entity_types") or []) if str(item).strip()]
    prompt = build_kg_plan_prompt(
        target=target,
        conversation=conversation,
        schema_brief=_schema_brief(schema),
        entity_types=entity_types,
        user_intent=user_intent,
        retrieval_topics=retrieval_topics,
    )
    plan = llm_model_invoke(llm, prompt, KGSearchPlan)
    if plan is None:
        print("【知识图谱检索】检索计划解析失败，改用确定性兜底计划")
        return fallback_plan(target, retrieval_topics)

    # 模型可能给出超限/空值，这里统一裁剪
    plan.focus = _clip(plan.focus or target, 200)
    plan.keywords = _clean_list(plan.keywords, MAX_KEYWORD_QUERIES)
    plan.entities = _clean_list(getattr(plan, "entities", None), 6)
    plan.entity_types = _clean_list(getattr(plan, "entity_types", None), 6)
    plan.semantic_query = str(plan.semantic_query or "").strip()
    plan.reason = _clip(plan.reason, 300)

    # 只保留图谱真有的实体类型，避免把不存在的类型传给服务端
    if entity_types and plan.entity_types:
        known = set(entity_types)
        kept = [item for item in plan.entity_types if item in known]
        if kept != plan.entity_types:
            dropped = [item for item in plan.entity_types if item not in known]
            print(f"【知识图谱检索】忽略图谱中不存在的实体类型：{dropped}")
        plan.entity_types = kept

    plan.traverse_depth = _clamp(plan.traverse_depth, 0, 2, 1)
    plan.max_chunks = _clamp(plan.max_chunks, 1, MAX_BODY_CHUNKS, 4)
    plan.body_chars = _clamp(plan.body_chars, BODY_CHARS_RANGE[0], BODY_CHARS_RANGE[1], 1500)
    if not plan.keywords and not plan.semantic_query:
        plan.keywords = [target]
        plan.semantic_query = target
    print(
        f"【知识图谱检索】计划：关键词={plan.keywords}；实体={plan.entities or '无'}；"
        f"语义问句={plan.semantic_query or '无'}；展开={plan.traverse_depth} 跳；"
        f"读回 {plan.max_chunks} 段/每段 {plan.body_chars} 字；思路：{plan.reason or '-'}"
    )
    return plan


# ---------------------------------------------------------------------------
# 结果归集：按 id 去重，保留首次出现的顺序（服务端已按 score 排好）
# ---------------------------------------------------------------------------


def _add_entity(bucket: Dict[str, Dict[str, Any]], item: Any) -> None:
    if not isinstance(item, dict):
        return
    node_id = str(item.get("id") or "").strip()
    if not node_id:
        return
    if node_id not in bucket:
        bucket[node_id] = dict(item)
        return
    # 同一实体可能被多路召回：保留信息更全的那一份
    current = bucket[node_id]
    for key in ("description", "type", "mentions", "aliases", "score"):
        if not current.get(key) and item.get(key):
            current[key] = item[key]


def _add_chunk(bucket: Dict[str, Dict[str, Any]], item: Any) -> None:
    if not isinstance(item, dict):
        return
    node_id = str(item.get("id") or "").strip()
    if node_id and node_id not in bucket:
        bucket[node_id] = dict(item)


def _clean_label(text: Any) -> str:
    """清理标题类字段：远程图谱的 title 偶尔带 NUL/控制字符，直接塞进提示词会污染上下文。"""
    raw = str(text or "")
    cleaned = "".join(ch for ch in raw if ch.isprintable() or ch in "\t")
    return " ".join(cleaned.split()).strip()


def _title_hint(title: Any, full_name: str) -> str:
    """文档标题（可能是简称）只在"像真的标题"时才给出，避免把脏数据喂给模型。

    远程图谱里部分 Document 的 ``title`` 是损坏的（清掉控制字符后只剩拉丁字母碎片），
    这类标题既不帮助识别、又可能诱使模型拿它当文档名引用，所以直接丢弃。
    """
    text = _clean_label(title)
    if not text or text == full_name:
        return ""
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in text)
    related = text in full_name or full_name in text
    return text if (has_cjk or related) else ""


def _document_full_name(record: Dict[str, Any]) -> str:
    """文档的**完整名称**（含扩展名的文件名）；没有 path 时才退回图谱标题。

    远程图谱里 ``Document.title`` 往往是省略过的标题（如“2024年…项目”），而真正的完整
    名称在 ``path`` 的文件名里（如“…的通知（药监综械注〔2024〕27号）.docx”）。写作引用必须
    用完整名称，所以这里统一以文件名为准。
    """
    return _file_name_of(record.get("path")) or _clean_label(record.get("title"))


def _add_document(bucket: Dict[str, Dict[str, Any]], item: Any) -> None:
    if not isinstance(item, dict):
        return
    node_id = str(item.get("id") or "").strip()
    if not node_id:
        return
    record = dict(item)
    record["full_name"] = _document_full_name(record)
    if node_id not in bucket:
        bucket[node_id] = record
        return
    current = bucket[node_id]
    for key in ("path", "title", "chunk_count", "full_name"):
        if not current.get(key) and record.get(key):
            current[key] = record[key]


def _add_relation(bucket: Dict[str, Dict[str, Any]], rel: Dict[str, Any]) -> None:
    """关系按 (源, 类型, 目标) 去重，保留描述/权重更完整的一条。"""
    source = str(rel.get("source") or "").strip()
    target = str(rel.get("target") or "").strip()
    rel_type = str(rel.get("type") or "").strip()
    if not source or not target or not rel_type:
        return
    key = f"{source}|{rel_type}|{target}"
    if key not in bucket:
        bucket[key] = dict(rel)
        return
    current = bucket[key]
    for field in ("description", "weight", "score", "source_name", "target_name"):
        if not current.get(field) and rel.get(field):
            current[field] = rel[field]


def _collect_keyword_results(
    payload: Dict[str, Any],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
) -> None:
    for item in payload.get("entities") or []:
        _add_entity(entities, item)
    for item in payload.get("chunks") or []:
        _add_chunk(chunks, item)
    for item in payload.get("documents") or []:
        _add_document(documents, item)


def _collect_semantic_results(
    payload: Dict[str, Any],
    entities: Dict[str, Dict[str, Any]],
    relations: Dict[str, Dict[str, Any]],
) -> None:
    for item in payload.get("entities") or []:
        _add_entity(entities, item)
    for item in payload.get("relations") or []:
        if not isinstance(item, dict):
            continue
        _add_relation(
            relations,
            {
                "source": item.get("source_id"),
                "target": item.get("target_id"),
                "type": item.get("type"),
                "source_name": item.get("source_name"),
                "target_name": item.get("target_name"),
                "description": item.get("description"),
                "weight": item.get("weight"),
                "score": item.get("score"),
            },
        )


def _name_key(text: Any) -> str:
    """名称归一化：NFKC（全角/兼容字符）+ 去空白 + 小写。"""
    return "".join(
        unicodedata.normalize("NFKC", str(text or "")).split()
    ).lower()


def _split_alias_text(value: Any) -> List[str]:
    """把字符串别名按中英文逗号、顿号、分号、斜杠拆开。"""
    return [
        part.strip()
        for part in re.split(r"[,，、;；/|]", str(value or ""))
        if part.strip()
    ]


def _plan_corpus(
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
    *,
    split_aliases: bool = False,
) -> List[str]:
    """把“标识是否真的存在”可能出现的文本收成一份归一化语料。

    实体名只覆盖图谱节点；测试标识、编号这类内容常常只写在分块正文或文件名里，
    因此必须把分块与文档的文字一起纳入，否则正常资料会被误判为“未找到”。

    ``split_aliases=True`` 用于显式约束匹配：别名可能是“甲、乙”这样的字符串，
    需要拆开后逐项比较；默认保持原有普通实体召回口径不变。
    """
    values: List[Any] = []

    def add_aliases(raw: Any) -> None:
        if isinstance(raw, str):
            values.extend(_split_alias_text(raw) if split_aliases else [raw])
        elif isinstance(raw, (list, tuple)):
            for item in raw:
                if split_aliases:
                    values.extend(_split_alias_text(item))
                else:
                    values.append(item)

    for item in (entities or {}).values():
        values.append(item.get("name"))
        add_aliases(item.get("aliases"))
        values.append(item.get("description"))
    for item in (chunks or {}).values():
        values.extend(
            item.get(key) for key in ("title", "document_title", "snippet", "text")
        )
    for item in (documents or {}).values():
        values.extend(item.get(key) for key in ("full_name", "title", "path"))
    # 保留空白与标点作为 token 分隔符；只做 NFKC + 大小写归一化。
    return [
        unicodedata.normalize("NFKC", str(value or "")).casefold().strip()
        for value in values
        if str(value or "").strip()
    ]


KG_CONSTRAINT_PROMPT = """你是企业文档智能体中的知识图谱检索意图解析器。

请理解用户的原始需求，并将其转换为结构化的检索主题与检索约束。

区分以下信息：
1. retrieval_topics：用户希望检索的业务主题或问题。
2. required：用户明确要求检索结果必须命中某个对象。
3. allow_only：用户明确限定只能使用某个实体、标识或文档作为证据来源。
4. exclude：用户明确禁止检索或使用某个对象。

请根据完整语义判断，不要仅根据个别关键词决定约束类型。
注意区分检索主题、证据来源限制和最终文档的写作要求。
例如，“只检索设备维护相关资料”属于主题范围；
“只依据设备维护制度”属于证据来源限制。

“另存为/保存为/导出为/命名为/输出为/文件名”后面的文件名是输出命名要求，
不是检索约束，也不是检索主题；不要把它放进 constraints 或 retrieval_topics。
只有用户明确要求“检索/引用/依据/使用某份已有文档”时，才可以把文档作为检索约束。

只提取用户明确提出的要求，不得根据文档标题、检索计划、知识图谱内容或助手历史推断用户约束。
每项约束必须提供用户原话中的 value_span 和 evidence_span；value_span 必须是 evidence_span 的子串。
value 必须忠实于用户指定的对象，不得自行补充或编造。

如果对象、指代或约束语义无法确定，标记为 ambiguous 或 unresolved，并要求澄清。
没有对应信息时返回空列表。
必须显式填写 needs_clarification；需要澄清时填写 clarification_reason，不需要时为 null。
不要回答用户问题，不要执行检索。严格按照结构化输出 Schema 返回结果。"""


def build_kg_constraint_prompt(user_text: str) -> str:
    return KG_CONSTRAINT_PROMPT + "\n\n【用户原始输入】\n" + str(user_text or "")


def parse_kg_constraints(
    llm: Any,
    user_text: str,
) -> KGConstraintParseResult:
    """用现有结构化输出机制解析用户显式检索约束。

    只负责“用户要求了什么”；标识是否真实存在由后续确定性检索校验。
    """
    text = str(user_text or "").strip()
    if not text:
        return KGConstraintParseResult(
            constraints=[],
            retrieval_topics=[],
            needs_clarification=False,
            clarification_reason=None,
        )
    if llm is None:
        raise KGConstraintError(
            "知识图谱检索约束解析不可用，无法安全执行检索。"
        )
    result, diagnostics = llm_model_invoke_detailed(
        llm,
        build_kg_constraint_prompt(text),
        KGConstraintParseResult,
        retry=2,
        feedback=True,
        salvage=False,
        fallback_policy="none",
    )
    if result is None:
        raise KGConstraintError(
            "检索约束解析失败："
            + (diagnostics.get("last_error") or "模型未返回可解析的结构化结果")
        )
    _strip_output_filename_constraints(result, text)
    return result


_TITLE_SPAN_RE = re.compile(r"《[^》]*》|“[^”]*”|\"[^\"]*\"|『[^』]*』")
_RESTRICTION_CUE_RE = re.compile(
    r"只检索|仅检索|只依据|仅依据|只使用|仅使用|必须来自|限定为|只用|仅用|只查|仅查"
    r"|不要检索|不得使用|禁止使用|排除|不使用|不检索|不依据"
)
_OUTPUT_CUE_RE = re.compile(
    r"另存为|保存为|导出为|命名为|输出为|另存至|保存至|文件名"
)
_FILENAME_RE = re.compile(
    r"[^\s，,。；;！？\n《》\"“”'‘’]+\.(?:docx|doc|pdf|xlsx|xls|pptx|ppt|txt|md|csv)",
    re.IGNORECASE,
)


def _output_filenames(user_text: str) -> set:
    """只提取“另存为/保存为/导出为/命名为”等输出命名语境下的文件名。"""
    result: set = set()
    for clause in re.split(r"[，,。；;！？\n]", str(user_text or "")):
        cue = _OUTPUT_CUE_RE.search(clause)
        if not cue:
            continue
        tail = clause[cue.end():]
        for match in _FILENAME_RE.finditer(tail):
            key = _name_key(match.group(0).strip("《》\"“”'‘’"))
            if key:
                result.add(key)
    return result


def _matches_output_filename(
    value: str,
    value_span: str,
    evidence_span: str,
    output_filenames: set,
) -> bool:
    if not output_filenames or not _OUTPUT_CUE_RE.search(evidence_span or ""):
        return False
    for raw in (value, value_span):
        key = _name_key(raw)
        if not key:
            continue
        if any(key == item or key in item or item in key for item in output_filenames):
            return True
    return False


def _strip_output_filename_constraints(
    result: KGConstraintParseResult,
    user_text: str,
) -> None:
    """输出文件名不是 KG 检索资料；从 constraints/topics 中移除误识别项。"""
    output_filenames = _output_filenames(user_text)
    if not output_filenames:
        return
    result.constraints = [
        item
        for item in result.constraints
        if not (
            _matches_output_filename(
                item.value, item.value_span, item.evidence_span, output_filenames
            )
            and (
                item.kind == "document"
                or _FILENAME_RE.search(item.value or "")
                or _FILENAME_RE.search(item.value_span or "")
            )
        )
    ]
    result.retrieval_topics = [
        topic
        for topic in result.retrieval_topics
        if not _matches_output_filename(
            topic.value, topic.value, topic.evidence_span, output_filenames
        )
    ]


def _evidence_is_title_only(item: KGExplicitConstraint, user_text: str) -> bool:
    """防止模型把书名号内的标题词升级为实体/文档约束。

    这不是语义解析：只检查 evidence_span 是否完全落在标题区间内。
    identifier 不受影响；标题前紧邻明确的限制词时也放行。
    """
    if item.kind == "identifier":
        return False
    evidence = normalize_span(item.evidence_span)
    if not evidence:
        return False
    text = str(user_text or "")
    for match in _TITLE_SPAN_RE.finditer(text):
        if evidence not in normalize_span(match.group(0)):
            continue
        prefix = text[max(0, match.start() - 40):match.start()]
        if _RESTRICTION_CUE_RE.search(prefix):
            return False
        return True
    return False


def _value_matches_span(item: KGExplicitConstraint) -> bool:
    """value 与 value_span 一致性校验。

    identifier 允许 value 作为完整 token 出现在 value_span 中，例如
    value=KG-DEMO-20261102、value_span=测试标识KG-DEMO-20261102；
    但 KG-DEMO-1 不能匹配 KG-DEMO-10。
    entity/document 保持严格归一化相等，避免放松实体/文档边界。
    """
    value = normalize_span(item.value).casefold()
    span = normalize_span(item.value_span).casefold()
    if not value or not span:
        return False
    if value == span:
        return True
    if item.kind == "identifier":
        return _identifier_hit(item.value, item.value_span)
    return False


def validate_kg_constraints(
    result: KGConstraintParseResult,
    user_text: str,
) -> None:
    """用原文依据校验 LLM 解析结果；不负责判断标识是否存在于图谱。"""
    if result.needs_clarification:
        if not str(result.clarification_reason or "").strip():
            raise KGConstraintError("检索约束需要澄清，但未提供澄清原因。")
        raise KGConstraintError(result.clarification_reason)

    seen: Dict[Tuple[str, str], str] = {}
    for item in result.constraints:
        if item.status != "resolved":
            raise KGConstraintError(
                f"检索约束“{item.value or item.value_span}”状态为 {item.status}，"
                "请明确指定需要检索的对象。"
            )
        if not str(item.value or "").strip():
            raise KGConstraintError("检索约束缺少 value，请明确指定对象。")
        if not str(item.evidence_span or "").strip():
            raise KGConstraintError(f"检索约束“{item.value}”缺少原文依据。")
        if not is_grounded(item.evidence_span, user_text):
            raise KGConstraintError(
                f"检索约束“{item.value}”的原文依据未逐字出现在用户输入中。"
            )
        if _evidence_is_title_only(item, user_text):
            raise KGConstraintError(
                f"检索约束“{item.value}”只来自书名号内的标题，不能作为强制检索对象。"
            )
        if not str(item.value_span or "").strip():
            raise KGConstraintError(f"检索约束“{item.value}”缺少 value_span。")
        if not is_grounded(item.value_span, item.evidence_span):
            raise KGConstraintError(
                f"检索约束“{item.value}”的 value_span 不在 evidence_span 中。"
            )
        if not _value_matches_span(item):
            raise KGConstraintError(
                f"检索约束 value“{item.value}”与 value_span“{item.value_span}”不一致。"
            )

        key = (item.kind, _name_key(item.value))
        previous = seen.get(key)
        if previous and previous != item.effect:
            # required + allow_only 是兼容的，allow_only 更严格；exclude 与任何正向效果冲突。
            if {previous, item.effect} <= {"required", "allow_only"}:
                seen[key] = "allow_only" if "allow_only" in (previous, item.effect) else "required"
                continue
            raise KGConstraintError(
                f"对象“{item.value}”同时被要求包含和排除，请明确检索范围。"
            )
        seen[key] = item.effect

    for topic in result.retrieval_topics:
        if not str(topic.value or "").strip():
            raise KGConstraintError("普通检索主题缺少 value。")
        if not str(topic.evidence_span or "").strip():
            raise KGConstraintError(f"普通检索主题“{topic.value}”缺少原文依据。")
        if not is_grounded(topic.evidence_span, user_text):
            raise KGConstraintError(
                f"普通检索主题“{topic.value}”的原文依据未逐字出现在用户输入中。"
            )




def _summarize_constraints(items: Sequence[KGExplicitConstraint]) -> str:
    required = [item.value for item in items if item.effect == "required"]
    allow_only = [item.value for item in items if item.effect == "allow_only"]
    exclude = [item.value for item in items if item.effect == "exclude"]
    return (
        f"必须包含={required or '无'}；"
        f"只允许={allow_only or '无'}；排除={exclude or '无'}"
    )


_CONSTRAINT_TOKEN_RE = re.compile(
    r"[0-9a-z]+(?:[-.][0-9a-z]+)*"
    r"|[\u4e00-\u9fff]+(?:[-.][\u4e00-\u9fff0-9a-z]+)*"
)


def _constraint_tokens(text: Any) -> List[str]:
    normalized = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return _CONSTRAINT_TOKEN_RE.findall(normalized)


def _identifier_hit(identifier: str, text: Any) -> bool:
    """完整 token 匹配：KG-DEMO-1 不会命中 KG-DEMO-1-OLD。

    对“设备-甲-001”这类中英混合标识，额外允许 CJK 前缀紧邻的情况；
    仍要求标识边界，避免 KG-DEMO-1 误命中 KG-DEMO-10。
    """
    key = _name_key(identifier)
    if not key:
        return False
    if key in set(_constraint_tokens(text)):
        return True
    normalized = unicodedata.normalize("NFKC", str(text or "")).casefold()
    pattern = rf"(?<![a-z0-9.-]){re.escape(key)}(?![a-z0-9.-])"
    return re.search(pattern, normalized) is not None


def _entity_registry(
    entities: Dict[str, Dict[str, Any]],
) -> Dict[str, set]:
    registry: Dict[str, set] = {}
    for entity_id, item in (entities or {}).items():
        for name in _entity_names(item):
            key = _name_key(name)
            if key:
                registry.setdefault(key, set()).add(str(entity_id))
    return registry


def _entity_names(item: Dict[str, Any]) -> List[str]:
    names: List[str] = [str(item.get("name") or "")]
    aliases = item.get("aliases")
    if isinstance(aliases, str):
        names.extend(_split_alias_text(aliases))
    elif isinstance(aliases, (list, tuple)):
        for alias in aliases:
            names.extend(_split_alias_text(alias))
    return [name for name in names if str(name).strip()]


def _entity_names_by_id(
    entities: Dict[str, Dict[str, Any]],
) -> Dict[str, List[str]]:
    return {
        str(entity_id): _entity_names(item)
        for entity_id, item in (entities or {}).items()
    }


def _document_identity_index(
    documents: Dict[str, Dict[str, Any]],
) -> Dict[str, set]:
    index: Dict[str, set] = {}
    for document_id, item in (documents or {}).items():
        for field in ("id", "full_name", "title", "path"):
            key = _name_key(item.get(field))
            if key:
                index.setdefault(key, set()).add(str(document_id))
    return index


def _constraint_identity(
    item: KGExplicitConstraint,
    entity_registry: Dict[str, set],
    document_index: Dict[str, set],
) -> Tuple[str, str]:
    """把别名/规范名、文档名/document_id 归一到同一对象身份。"""
    if item.kind == "entity":
        entity_ids = entity_registry.get(_name_key(item.value), set())
        if len(entity_ids) > 1:
            raise KGConstraintError(
                f"实体“{item.value}”匹配到多个不同实体，无法判断约束冲突。"
            )
        if entity_ids:
            return ("entity", next(iter(entity_ids)))
        return ("entity_name", _name_key(item.value))
    if item.kind == "document":
        document_ids = document_index.get(_name_key(item.value), set())
        if len(document_ids) > 1:
            raise KGConstraintError(
                f"文档“{item.value}”匹配到多个不同文档，无法判断约束冲突。"
            )
        if document_ids:
            return ("document", next(iter(document_ids)))
        return ("document_name", _name_key(item.value))
    return ("identifier", _name_key(item.value))


def _check_runtime_conflicts(
    constraints: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
) -> None:
    """检索到实体/文档后，按对象身份检查 exclude 与正向约束是否冲突。

    不同对象允许同时 required/exclude 或 allow_only/exclude；
    同一对象（含别名/规范名、文档名/document_id）才冲突。
    """
    if not constraints:
        return
    entity_registry = _entity_registry(entities)
    document_index = _document_identity_index(documents)
    grouped: Dict[Tuple[str, str], List[KGExplicitConstraint]] = {}
    for item in constraints:
        identity = _constraint_identity(item, entity_registry, document_index)
        grouped.setdefault(identity, []).append(item)

    for items in grouped.values():
        has_exclude = any(item.effect == "exclude" for item in items)
        has_positive = any(
            item.effect in ("required", "allow_only") for item in items
        )
        if has_exclude and has_positive:
            values = "、".join(item.value for item in items)
            raise KGConstraintError(
                f"同一对象同时被要求使用和排除（{values}），请明确检索范围。"
            )


def _span_contains_occurrence(
    text: str, span: str, position: int, length: int
) -> bool:
    start = 0
    while True:
        index = text.find(span, start)
        if index < 0:
            return False
        if index <= position and position + length <= index + len(span):
            return True
        start = index + 1


def _is_cjk_char(char: str) -> bool:
    return bool(char) and "\u4e00" <= char <= "\u9fff"


def _entity_boundary_ok(text: str, position: int, length: int) -> bool:
    """中文短语边界：避免“星桥”命中“星桥项目”、“设备”命中“云杉设备”。"""
    before = text[position - 1] if position > 0 else ""
    after = text[position + length:]
    if before and _is_cjk_char(before) and before not in _ENTITY_PREV_OK:
        return False
    if after and _is_cjk_char(after[0]) and not any(
        after.startswith(item) for item in _ENTITY_NEXT_TAILS
    ):
        return False
    return True


def _entity_text_hit(
    value: str,
    text: Any,
    registry: Dict[str, set],
    names_by_id: Optional[Dict[str, List[str]]] = None,
) -> bool:
    """中文实体精确匹配：必须检查当前 text，不能因 registry 命中就直接算命中。

    如果 value 是某个实体的名称/别名，则把该实体的规范名和全部别名都展开为
    needles，避免“排除别名但文档写规范名”时漏删。
    """
    key = _name_key(value)
    if not key:
        return False
    entity_ids = registry.get(key)
    if entity_ids and len(entity_ids) > 1:
        raise KGConstraintError(
            f"实体“{value}”匹配到多个不同实体，无法确定检索范围。"
        )

    needles: List[str] = [key]
    if entity_ids and names_by_id:
        for entity_id in entity_ids:
            for name in names_by_id.get(entity_id, []):
                name_key = _name_key(name)
                if name_key and name_key not in needles:
                    needles.append(name_key)

    normalized = _name_key(text)
    for needle in needles:
        longer_names = [
            name for name in registry if len(name) > len(needle) and needle in name
        ]
        start = 0
        while True:
            position = normalized.find(needle, start)
            if position < 0:
                break
            if not any(
                _span_contains_occurrence(normalized, name, position, len(needle))
                for name in longer_names
            ) and _entity_boundary_ok(normalized, position, len(needle)):
                return True
            start = position + 1
    return False


def _constraint_corpus(
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
) -> List[str]:
    return _plan_corpus(entities or {}, chunks or {}, documents or {}, split_aliases=True)


def _document_hit(
    value: str,
    documents: Dict[str, Dict[str, Any]],
    corpus: Sequence[str],
    registry: Dict[str, set],
    names_by_id: Optional[Dict[str, List[str]]] = None,
) -> bool:
    key = _name_key(value)
    if not key:
        return False
    for item in (documents or {}).values():
        for field in ("full_name", "title", "path"):
            text = _name_key(item.get(field))
            if text and (key == text or key in text):
                return True
    if any(_identifier_hit(value, text) for text in corpus):
        return True
    return any(
        _entity_text_hit(value, text, registry, names_by_id) for text in corpus
    )


def _constraint_hit(
    constraint: KGExplicitConstraint,
    entities: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
    corpus: Sequence[str],
) -> bool:
    if constraint.kind == "identifier":
        return any(_identifier_hit(constraint.value, text) for text in corpus)
    registry = _entity_registry(entities)
    names_by_id = _entity_names_by_id(entities)
    if constraint.kind == "document":
        return _document_hit(
            constraint.value, documents, corpus, registry, names_by_id
        )
    return any(
        _entity_text_hit(constraint.value, text, registry, names_by_id)
        for text in corpus
    )


def _missing_explicit_constraints(
    constraints: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
) -> List[KGExplicitConstraint]:
    positives = [
        item for item in constraints if item.effect in ("required", "allow_only")
    ]
    if not positives:
        return []
    corpus = _constraint_corpus(entities, chunks, documents)
    return [
        item
        for item in positives
        if not _constraint_hit(item, entities, documents, corpus)
    ]


def _missing_allow_only_sources(
    constraints: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
    relations: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[KGExplicitConstraint]:
    """allow_only 必须能在允许的文档/分块证据里定位，实体描述不能替代来源授权。"""
    allows = [item for item in constraints if item.effect == "allow_only"]
    if not allows:
        return []
    corpus = _plan_corpus({}, chunks, documents, split_aliases=True)
    missing: List[KGExplicitConstraint] = []
    for item in allows:
        if _constraint_hit(item, entities, documents, corpus):
            continue
        if _relation_chunks_for_constraint(item, entities, chunks, relations):
            continue
        missing.append(item)
    return missing


def _missing_required_in_allowed_evidence(
    constraints: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
) -> List[KGExplicitConstraint]:
    """存在 allow_only 时，required 必须在允许的文档/分块证据内得到满足。

    不能仅凭实体描述或未授权文档里的字符串命中就认为 required 已满足。
    """
    required = [item for item in constraints if item.effect == "required"]
    if not required or not any(
        item.effect == "allow_only" for item in constraints
    ):
        return []
    corpus = _plan_corpus({}, chunks, documents, split_aliases=True)
    return [
        item
        for item in required
        if not _constraint_hit(item, entities, documents, corpus)
    ]


def _missing_effective_constraints(
    constraints: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
    relations: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[KGExplicitConstraint]:
    missing = _missing_explicit_constraints(constraints, entities, chunks, documents)
    seen = {(item.kind, _name_key(item.value)) for item in missing}
    extra = _missing_allow_only_sources(
        constraints, entities, chunks, documents, relations
    )
    extra += _missing_required_in_allowed_evidence(
        constraints, entities, chunks, documents
    )
    for item in extra:
        key = (item.kind, _name_key(item.value))
        if key not in seen:
            missing.append(item)
            seen.add(key)
    return missing


async def _probe_missing_constraints(
    kg: RemoteKGTool,
    missing: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
) -> List[KGExplicitConstraint]:
    """对未命中的显式约束逐个做精确关键词补充检索。

    网络/服务异常向上抛出，不能把“查询失败”写成“标识不存在”。
    """
    unresolved: List[KGExplicitConstraint] = []
    for constraint in missing:
        try:
            payload = await kg.keyword_search(
                constraint.value, kinds=None, limit=50
            )
        except RemoteKGNotFoundError:
            # “查无此标识”是正常负结果；超时/连接/鉴权等异常继续向上抛。
            unresolved.append(constraint)
            continue
        _collect_keyword_results(payload or {}, entities, chunks, documents)
        corpus = _constraint_corpus(entities, chunks, documents)
        if _constraint_hit(constraint, entities, documents, corpus):
            print(f"【知识图谱检索】显式约束补查命中：{constraint.value}")
        else:
            unresolved.append(constraint)
    return unresolved


def _constraint_entity_hit(
    constraint: KGExplicitConstraint,
    item: Dict[str, Any],
    registry: Dict[str, set],
) -> bool:
    names: List[str] = [str(item.get("name") or "")]
    aliases = item.get("aliases")
    if isinstance(aliases, str):
        names.extend(_split_alias_text(aliases))
    elif isinstance(aliases, (list, tuple)):
        for alias in aliases:
            names.extend(_split_alias_text(alias))
    if constraint.kind == "document":
        return False
    if constraint.kind == "identifier":
        names.append(str(item.get("description") or ""))
        return any(_identifier_hit(constraint.value, name) for name in names)
    key = _name_key(constraint.value)
    if not key:
        return False
    if len(registry.get(key, set())) > 1:
        raise KGConstraintError(
            f"实体“{constraint.value}”匹配到多个不同实体，无法确定排除范围。"
        )
    return any(_name_key(name) == key for name in names)


def _constraint_text_hit(
    constraint: KGExplicitConstraint,
    text: Any,
    registry: Dict[str, set],
    names_by_id: Optional[Dict[str, List[str]]] = None,
) -> bool:
    if constraint.kind == "document":
        key = _name_key(constraint.value)
        return bool(key) and key in _name_key(text)
    if constraint.kind == "identifier":
        return _identifier_hit(constraint.value, text)
    return _entity_text_hit(constraint.value, text, registry, names_by_id)


def _apply_exclusions(
    constraints: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
    relations: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, int]:
    """按 exclude 约束移除命中的实体/分块/文档/关系；不影响缺失判定。"""
    negatives = [item for item in constraints if item.effect == "exclude"]
    if not negatives:
        return {}
    registry = _entity_registry(entities)
    names_by_id = _entity_names_by_id(entities)
    removed = {"entities": 0, "chunks": 0, "documents": 0, "relations": 0}
    removed_entity_ids: set = set()

    for entity_id, item in list(entities.items()):
        if any(
            _constraint_entity_hit(constraint, item, registry)
            for constraint in negatives
        ):
            removed_entity_ids.add(str(entity_id))
            del entities[entity_id]
            removed["entities"] += 1

    removed_document_ids: set = set()
    for document_id, item in list(documents.items()):
        text = " ".join(
            str(item.get(key) or "") for key in ("full_name", "title", "path")
        )
        if any(
            _constraint_text_hit(constraint, text, registry, names_by_id)
            for constraint in negatives
        ):
            removed_document_ids.add(str(document_id))
            del documents[document_id]
            removed["documents"] += 1

    for chunk_id, item in list(chunks.items()):
        if str(item.get("document_id") or "") in removed_document_ids:
            del chunks[chunk_id]
            removed["chunks"] += 1
            continue
        text = " ".join(
            str(item.get(key) or "")
            for key in ("title", "document_title", "snippet", "text")
        )
        if any(
            _constraint_text_hit(constraint, text, registry, names_by_id)
            for constraint in negatives
        ):
            del chunks[chunk_id]
            removed["chunks"] += 1

    if relations is not None and removed_entity_ids:
        for relation_key, relation in list(relations.items()):
            source = str(relation.get("source") or "")
            target = str(relation.get("target") or "")
            if source in removed_entity_ids or target in removed_entity_ids:
                del relations[relation_key]
                removed["relations"] += 1

    return removed if any(removed.values()) else {}


def _relation_chunks_for_constraint(
    item: KGExplicitConstraint,
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    relations: Optional[Dict[str, Dict[str, Any]]],
) -> set:
    """按 MENTIONS/REFERENCES 关系定位单个 allow_only 实体对应的分块。

    注意：MENTIONS 与 REFERENCES 的语义、端点类型和方向可能不同。
    当前只把它们当作候选关联；阶段 5 必须确认 KG 协议后才能作为来源授权依据。
    """
    if item.kind != "entity" or not relations:
        return set()
    registry = _entity_registry(entities)
    entity_ids = registry.get(_name_key(item.value), set())
    if len(entity_ids) > 1:
        raise KGConstraintError(
            f"实体“{item.value}”匹配到多个不同实体，无法确定 allow_only 来源。"
        )
    allowed: set = set()
    for relation in relations.values():
        relation_type = str(relation.get("type") or "").upper()
        if not any(
            marker in relation_type
            for marker in ("MENTION", "REFERENCE", "提及", "引用")
        ):
            continue
        source = str(relation.get("source") or "")
        target = str(relation.get("target") or "")
        if target in entity_ids and source in chunks:
            allowed.add(source)
        elif source in entity_ids and target in chunks:
            allowed.add(target)
    return allowed


def _relation_allowed_chunks(
    allows: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    relations: Optional[Dict[str, Dict[str, Any]]],
) -> set:
    allowed: set = set()
    for item in allows:
        allowed |= _relation_chunks_for_constraint(item, entities, chunks, relations)
    return allowed


def _apply_allow_only(
    constraints: Sequence[KGExplicitConstraint],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
    relations: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, int]:
    """把证据收窄到 allow_only 白名单：只保留命中的文档及其分块。

    实体名/别名命中与分块正文命中只能证明“内容相关”，不自动等于“来源归属”。
    当前作为无可靠关系时的回退；严格来源授权仍需 document_id 或可靠关系，
    阶段 5 需用真实 KG 数据确认边界。
    """
    allows = [item for item in constraints if item.effect == "allow_only"]
    if not allows:
        return {}
    registry = _entity_registry(entities)
    names_by_id = _entity_names_by_id(entities)

    matched_documents: set = set()
    for document_id, item in (documents or {}).items():
        text = " ".join(
            str(item.get(key) or "") for key in ("full_name", "title", "path")
        )
        if any(
            _constraint_text_hit(constraint, text, registry, names_by_id)
            for constraint in allows
        ):
            matched_documents.add(str(document_id))

    matched_chunks: set = set()
    for chunk_id, item in (chunks or {}).items():
        text = " ".join(
            str(item.get(key) or "")
            for key in ("title", "document_title", "snippet", "text")
        )
        if any(
            _constraint_text_hit(constraint, text, registry, names_by_id)
            for constraint in allows
        ):
            matched_chunks.add(str(chunk_id))

    matched_chunks |= _relation_allowed_chunks(
        allows, entities, chunks, relations
    )

    keep_documents = set(matched_documents)
    for chunk_id in matched_chunks:
        document_id = str((chunks.get(chunk_id) or {}).get("document_id") or "")
        if document_id:
            keep_documents.add(document_id)

    keep_chunks = set(matched_chunks)
    for chunk_id, item in (chunks or {}).items():
        if str(item.get("document_id") or "") in keep_documents:
            keep_chunks.add(str(chunk_id))

    removed = {"chunks": 0, "documents": 0}
    for document_id in list((documents or {}).keys()):
        if str(document_id) not in keep_documents:
            del documents[document_id]
            removed["documents"] += 1
    for chunk_id in list((chunks or {}).keys()):
        if str(chunk_id) not in keep_chunks:
            del chunks[chunk_id]
            removed["chunks"] += 1
    return removed if any(removed.values()) else {}


def _collect_subgraph(
    payload: Dict[str, Any],
    entities: Dict[str, Dict[str, Any]],
    chunks: Dict[str, Dict[str, Any]],
    documents: Dict[str, Dict[str, Any]],
    relations: Dict[str, Dict[str, Any]],
    name_map: Dict[str, str],
) -> None:
    """把遍历得到的子图并入结果：实体/分块/文档按节点收，RELATES 边按关系收。"""
    for node in payload.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or "").strip()
        kind = str(node.get("kind") or "").lower()
        properties = node.get("properties") or {}
        name = str(node.get("name") or node_id)
        if node_id and name:
            name_map[node_id] = name
        if kind == "entity":
            _add_entity(
                entities,
                {
                    "id": node_id,
                    "name": name,
                    "type": node.get("type") or "",
                    "description": properties.get("description") or "",
                    "mentions": properties.get("mention_count"),
                    "aliases": properties.get("aliases") or [],
                },
            )
        elif kind == "chunk":
            _add_chunk(
                chunks,
                {
                    "id": node_id,
                    "document_title": properties.get("document_title") or "",
                    "document_id": properties.get("document_id") or "",
                    "chunk_index": properties.get("index"),
                },
            )
        elif kind == "document":
            _add_document(
                documents,
                {
                    "id": node_id,
                    "title": name,
                    "path": properties.get("path") or "",
                    "chunk_count": properties.get("chunk_count"),
                },
            )
    for edge in payload.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        if str(edge.get("type") or "") != "RELATES":  # 只有实体间的关系对写作有用
            continue
        properties = edge.get("properties") or {}
        _add_relation(
            relations,
            {
                "source": edge.get("source"),
                "target": edge.get("target"),
                "type": properties.get("type") or "相关",
                "description": properties.get("description") or "",
                "weight": properties.get("weight"),
            },
        )


# ---------------------------------------------------------------------------
# 结果渲染：每行都以【类别】开头，写作节点可以直接引用
# ---------------------------------------------------------------------------


def _entity_label(entity: Dict[str, Any]) -> str:
    """实体名的展示文本，取不到名字时退回 id。"""
    return str(entity.get("name") or entity.get("id") or "").strip()


def _fmt_entity(entity: Dict[str, Any]) -> str:
    """【实体】名称（类型｜提及次数｜别名｜相关度）：描述"""
    name = _clean_label(_entity_label(entity))
    extras: List[str] = []
    entity_type = str(entity.get("type") or "").strip()
    if entity_type:
        extras.append(entity_type)
    mentions = entity.get("mentions")
    if isinstance(mentions, int) and not isinstance(mentions, bool) and mentions > 0:
        extras.append(f"提及 {mentions} 次")
    aliases = [str(item) for item in (entity.get("aliases") or []) if str(item).strip()]
    if aliases:
        extras.append("别名：" + "、".join(aliases[:4]))
    score = entity.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        extras.append(f"相关度 {float(score):.2f}")
    head = f"【实体】{name}" + (f"（{'｜'.join(extras)}）" if extras else "")
    description = _clip(entity.get("description"), 300)
    return f"{head}：{description}" if description else head


def _fmt_chunk(chunk: Dict[str, Any], documents: Dict[str, Dict[str, Any]]) -> str:
    """【分块】《完整文件名.docx》第 N 段（chunk-id）：摘要或正文片段

    分块自带的 ``document_title`` 常常只是章节/附件标题（如“附件1”），不能当文档名用，
    所以这里按 ``document_id`` 取完整文件名。
    """
    doc_id = str(chunk.get("document_id") or "").strip()
    full_name = str((documents.get(doc_id) or {}).get("full_name") or "").strip()
    index = chunk.get("chunk_index", chunk.get("index"))
    if full_name:
        location = f"《{full_name}》"
    elif doc_id:
        location = f"文档 {doc_id} "
    else:
        location = ""
    if isinstance(index, int) and not isinstance(index, bool):
        location += f"第 {index} 段"
    location = location.strip() or "分块"
    text = _clip(chunk.get("snippet") or chunk.get("text") or "", 300)
    head = f"【分块】{location}（{chunk.get('id')}）"
    return f"{head}：{text}" if text else head


def _fmt_document(document: Dict[str, Any]) -> str:
    """【文档】《完整文件名.docx》（doc-id，17 个分块；图谱标题：简称；路径：…）"""
    full_name = str(document.get("full_name") or _document_full_name(document)).strip()
    title = _title_hint(document.get("title"), full_name)
    path = _clean_label(document.get("path"))
    count = document.get("chunk_count")
    count_text = ""
    if isinstance(count, int) and not isinstance(count, bool):
        count_text = f"，{count} 个分块"
    extras: List[str] = []
    if title and title != full_name:
        extras.append(f"图谱标题：{title}（仅供识别，引用时用完整名称）")
    if path:
        extras.append(f"路径：{path}")
    head = f"《{full_name}》" if full_name else "（文档名未知）"
    body = f"{document.get('id')}{count_text}" + (f"；{'；'.join(extras)}" if extras else "")
    return f"【文档】{head}（{body}）"


def _fmt_relation(relation: Dict[str, Any], name_map: Dict[str, str]) -> str:
    """【关系】甲 —创立→ 乙：描述（权重）"""
    source = str(
        relation.get("source_name")
        or name_map.get(relation.get("source"))
        or relation.get("source")
        or ""
    )
    target = str(
        relation.get("target_name")
        or name_map.get(relation.get("target"))
        or relation.get("target")
        or ""
    )
    rel_type = str(relation.get("type") or "关联")
    description = _clip(relation.get("description"), 200)
    weight = relation.get("weight")
    weight_text = ""
    if isinstance(weight, (int, float)) and not isinstance(weight, bool):
        weight_text = f"（权重 {float(weight):.2f}）"
    head = f"【关系】{source} —{rel_type}→ {target}"
    return f"{head}：{description}{weight_text}" if description else f"{head}{weight_text}"


def _fmt_body(
    payload: Dict[str, Any],
    name_map: Dict[str, str],
    documents: Dict[str, Dict[str, Any]],
) -> str:
    """【原文】《完整文件名.docx》第 N 段（chunk-id）：分块正文"""
    node = payload.get("node") or {}
    body = payload.get("body") or {}
    text = str(body.get("text") or "").strip()
    if not text:
        return ""
    node_id = str(node.get("id") or "").strip()
    properties = node.get("properties") or {}
    doc_id = str(properties.get("document_id") or "").strip()
    full_name = str((documents.get(doc_id) or {}).get("full_name") or "").strip()
    index = properties.get("index")
    if full_name:
        location = f"《{full_name}》"
    elif doc_id:
        location = f"文档 {doc_id} "
    else:
        location = str(name_map.get(node_id) or "")
    if isinstance(index, int) and not isinstance(index, bool):
        location += f"第 {index} 段"
    location = location.strip() or "分块"
    truncated = "（已截断）" if body.get("truncated") else ""
    head = f"【原文】{location}（{node_id}）{truncated}"
    return f"{head}：{text}"


def _edge_label(edge: Dict[str, Any]) -> str:
    """边的展示名：RELATES 用属性里的中文关系类型，其余用内置中文标签。"""
    properties = edge.get("properties") or {}
    edge_type = str(edge.get("type") or "")
    if edge_type == "RELATES":
        return str(properties.get("type") or "相关")
    return _EDGE_LABELS.get(edge_type, edge_type or "相关")


def _fmt_path(path: Dict[str, Any], name_map: Dict[str, str]) -> str:
    """【路径】甲 --创立--> 乙 → 乙 --任职于--> 丙（共 N 跳）"""
    edges = [edge for edge in (path.get("edges") or []) if isinstance(edge, dict)]
    if not edges:
        return ""
    hops = [
        "{} --{}--> {}".format(
            name_map.get(edge.get("source")) or edge.get("source"),
            _edge_label(edge),
            name_map.get(edge.get("target")) or edge.get("target"),
        )
        for edge in edges
    ]
    return "【路径】" + " → ".join(hops) + f"（共 {len(edges)} 跳）"


def _fmt_resolved_mention(mention: Dict[str, Any]) -> str:
    """【实体提及】"老张" → 张三（别名命中，分数 1.00）"""
    text = str(mention.get("text") or "").strip()
    resolved = mention.get("resolved") or {}
    if not text or not isinstance(resolved, dict) or not resolved:
        return ""
    extras: List[str] = []
    match = str(resolved.get("match") or "")
    if match:
        extras.append(_MATCH_LABELS.get(match, match))
    score = resolved.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        extras.append(f"分数 {float(score):.2f}")
    suffix = f"（{'，'.join(extras)}）" if extras else ""
    return f"【实体提及】“{text}” → {resolved.get('name') or resolved.get('id')}{suffix}"


# ---------------------------------------------------------------------------
# 检索主流程（异步）：协议 §11 的最小闭环
# ---------------------------------------------------------------------------


def _components_error(status: Dict[str, Any]) -> str:
    """从 status 响应里挑出各组件错误，拼成一句可读原因。"""
    failures: List[str] = []
    for name, component in (status.get("components") or {}).items():
        if not isinstance(component, dict) or component.get("ok"):
            continue
        failures.append(f"{name}: {component.get('error') or '异常'}")
    return "；".join(failures) or "知识图谱服务未就绪（ok=false）"


async def _run_kg_search(
    kg: RemoteKGTool,
    llm: Any,
    *,
    target: str,
    conversation: str,
    user_text: str,
    user_intent: str,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """执行一次完整检索，返回 ``(待写入 retrieved_content 的文本行, 可引用文档清单)``。

    正常情况下返回结果；任何真正的失败都以异常抛出，由节点统一转成 error 字段。
    可引用文档清单里每项含 ``full_name``（完整文件名，含扩展名）、``title``（图谱标题，
    可能只是简称）与 ``path``，写作节点据此把简称引用补全成完整文档名。
    """
    lines: List[str] = []
    try:
        # 企业权限（ACL/部门/密级/租户）必须由 KG 服务端在检索时过滤；
        # 本层只执行用户显式约束，假设返回结果已通过服务端授权。
        # 1. 先检查服务状态，服务不可用时不消耗约束解析的模型调用。
        status = await kg.get_status(probe_llm=False)
        if not status.get("ok"):
            raise KGRetrievalError(f"知识图谱服务未就绪，{_components_error(status)}")
        graph = (status.get("components") or {}).get("graph") or {}
        graph_empty = bool(graph.get("empty"))

        # 2. LLM 只负责理解用户要求；plan.entities 仅用于召回，不能升级为用户约束。
        constraint_result = parse_kg_constraints(llm, user_text)
        validate_kg_constraints(constraint_result, user_text)
        constraints = constraint_result.constraints
        if constraints or constraint_result.retrieval_topics:
            print(f"【知识图谱检索】显式检索约束：{_summarize_constraints(constraints)}")
            if constraint_result.retrieval_topics:
                print(
                    "【知识图谱检索】普通检索主题："
                    + "、".join(topic.value for topic in constraint_result.retrieval_topics)
                )

        # 3. 图谱概况 → 交给大模型产出检索计划
        schema = await kg.get_schema()
        plan = plan_search(
            llm,
            target=target,
            conversation=conversation,
            schema=schema,
            user_intent=user_intent,
            retrieval_topics=[topic.value for topic in constraint_result.retrieval_topics],
        )

        entities: Dict[str, Dict[str, Any]] = {}
        chunks: Dict[str, Dict[str, Any]] = {}
        documents: Dict[str, Dict[str, Any]] = {}
        relations: Dict[str, Dict[str, Any]] = {}
        name_map: Dict[str, str] = {}

        # 3. 关键词 + 语义并发召回
        semantic_query = plan.semantic_query or target
        tasks = [
            kg.semantic_search(
                semantic_query,
                entity_limit=SEMANTIC_ENTITY_LIMIT,
                relation_limit=SEMANTIC_RELATION_LIMIT,
                min_score=0.0,
                entity_types=plan.entity_types or None,
            )
        ]
        tasks += [
            kg.keyword_search(query, kinds=None, limit=KEYWORD_CHANNEL_LIMIT)
            for query in plan.keywords
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        # 先等所有并发请求收尾，再抛出第一个失败：避免关连接池时还有请求在飞
        for item in results:
            if isinstance(item, BaseException):
                raise item
        semantic_payload = results[0] if results else {}
        if isinstance(semantic_payload, dict):
            _collect_semantic_results(semantic_payload, entities, relations)
        for keyword_payload in results[1:]:
            if isinstance(keyword_payload, dict):
                _collect_keyword_results(keyword_payload, entities, chunks, documents)

        # 4. 用户原话里的说法对齐到图谱实体（use_llm=False：纯词典匹配，省一次模型调用）
        resolve_text = (user_text or target)[:RESOLVE_TEXT_MAX]
        if resolve_text:
            resolved = await kg.resolve_entities(
                resolve_text,
                use_llm=False,
                top_k=3,
                min_score=0.55,
                entity_types=plan.entity_types or None,
            )
            for mention in resolved.get("mentions") or []:
                if not isinstance(mention, dict):
                    continue
                mention_line = _fmt_resolved_mention(mention)
                if mention_line:
                    lines.append(mention_line)
                resolved_entity = mention.get("resolved")
                if isinstance(resolved_entity, dict) and resolved_entity.get("id"):
                    _add_entity(entities, resolved_entity)

        # 5. 从计划实体与命中实体出发取子图（0 跳时不展开）
        if plan.traverse_depth > 0:
            starts: List[str] = []
            for name in plan.entities:
                if name not in starts:
                    starts.append(name)
            for entity in list(entities.values())[:MAX_TRAVERSE_STARTS]:
                entity_id = str(entity.get("id") or "").strip()
                if entity_id and entity_id not in starts:
                    starts.append(entity_id)
            for start in starts[:MAX_TRAVERSE_STARTS]:
                try:
                    subgraph = await kg.traverse(
                        start,
                        start_kind="auto",
                        depth=plan.traverse_depth,
                        direction="both",
                        node_limit=TRAVERSE_NODE_LIMIT,
                        edge_limit=TRAVERSE_EDGE_LIMIT,
                    )
                except RemoteKGNotFoundError:
                    # 名字不在图谱里是正常情况（模型可能猜了名字），不算检索失败
                    print(f"【知识图谱检索】跳过图谱中不存在的起点：{start}")
                    continue
                _collect_subgraph(subgraph, entities, chunks, documents, relations, name_map)

        # 5.5 只校验用户原始需求中的显式约束；plan.entities 不参与强制存在性判定。
        if constraints:
            _check_runtime_conflicts(constraints, entities, documents)
            removed = _apply_exclusions(
                constraints, entities, chunks, documents, relations
            )
            if removed:
                print(f"【知识图谱检索】按排除约束移除：{removed}")
            narrowed = _apply_allow_only(
                constraints, entities, chunks, documents, relations
            )
            if narrowed:
                print(f"【知识图谱检索】按 allow_only 收窄证据：{narrowed}")

            missing = _missing_effective_constraints(
                constraints, entities, chunks, documents, relations
            )
            if missing:
                print(
                    "【知识图谱检索】显式约束未命中，执行精确补查："
                    + "、".join(item.value for item in missing)
                )
                missing = await _probe_missing_constraints(
                    kg, missing, entities, chunks, documents
                )

                # 补查可能重新带回被排除的对象，再过滤一次。
                removed = _apply_exclusions(
                    constraints, entities, chunks, documents, relations
                )
                if removed:
                    print(f"【知识图谱检索】补查后再次按排除约束移除：{removed}")
                narrowed = _apply_allow_only(
                constraints, entities, chunks, documents, relations
            )
                if narrowed:
                    print(f"【知识图谱检索】补查后再次按 allow_only 收窄证据：{narrowed}")
                # 补查可能新解析出实体/文档，必须重新检查对象身份冲突。
                _check_runtime_conflicts(constraints, entities, documents)
                missing = _missing_effective_constraints(
                    constraints, entities, chunks, documents, relations
                )

            if missing:
                raise KGRetrievalError(
                    "知识图谱中未找到指定标识："
                    + "、".join(item.value for item in missing)
                    + "；为避免用其他资料冒充结果，本次未生成文档"
                )

        # 6. 两个以上实体时查最短关系链
        entity_ids = [str(item.get("id")) for item in entities.values() if item.get("id")]
        if len(entity_ids) >= 2:
            try:
                found_paths = await kg.find_paths(
                    entity_ids[0], entity_ids[1], max_depth=PATH_MAX_DEPTH, limit=PATH_LIMIT
                )
                for path in found_paths.get("paths") or []:
                    if not isinstance(path, dict):
                        continue
                    name_map.update(
                        {
                            str(node.get("id")): str(node.get("name") or node.get("id"))
                            for node in (path.get("nodes") or [])
                            if isinstance(node, dict) and node.get("id")
                        }
                    )
                    path_line = _fmt_path(path, name_map)
                    if path_line:
                        lines.append(path_line)
            except RemoteKGNotFoundError:
                print("【知识图谱检索】两个实体之间无可用端点，跳过路径查找")

        # 7. 分块只带 document_id 与章节标题（常是“附件1”这类片段名），先回查文档节点补全完整文件名
        await _resolve_document_names(
            kg, documents, [chunk.get("document_id") for chunk in chunks.values()]
        )

        # 8. 批量读回分块原文作为证据
        chunk_ids = [str(item.get("id")) for item in chunks.values() if item.get("id")]
        if plan.max_chunks > 0 and chunk_ids:
            bodies = await kg.get_nodes_bodies(
                chunk_ids[: plan.max_chunks], max_chars=plan.body_chars
            )
            for payload in bodies.get("nodes") or []:
                if isinstance(payload, dict):
                    body_line = _fmt_body(payload, name_map, documents)
                    if body_line:
                        lines.append(body_line)

        # 9. 渲染实体/关系/分块/文档（原文之前，便于写作模型先看结论再看证据）
        document_lines = [_fmt_document(item) for item in list(documents.values())[:MAX_DOCUMENTS]]
        entity_lines = [_fmt_entity(item) for item in list(entities.values())[:MAX_ENTITIES]]
        relation_lines = [
            _fmt_relation(item, name_map)
            for item in list(relations.values())[:MAX_ENTITIES]
        ]
        chunk_lines = [_fmt_chunk(item, documents) for item in list(chunks.values())[:MAX_CHUNKS]]
        lines = document_lines + entity_lines + relation_lines + chunk_lines + [line for line in lines if line]

        semantic_mode = "-"
        if isinstance(semantic_payload, dict):
            semantic_mode = str(semantic_payload.get("mode") or "-")
        header = (
            f"【知识图谱检索】目标：{target}｜焦点：{plan.focus}｜"
            f"实体 {len(entities)} 个、关系 {len(relations)} 条、分块 {len(chunks)} 个、"
            f"文档 {len(documents)} 个｜语义模式 {semantic_mode}"
            f"{'｜图谱当前为空' if graph_empty else ''}"
        )
        lines.insert(0, header)

        # 引用清单：把完整文档名一次性列清楚，写作时照抄，避免用"附件1"这类简称引用
        citations = _collect_citations(documents)
        if citations:
            names = [item["full_name"] for item in citations[:MAX_CITATION_DOCS]]
            lines.insert(1, "【可引用文档】" + "｜".join(f"《{name}》" for name in names))

        # 三路召回全空时明确告诉上层"图里没有"，避免写作模型把空结果当成"没查"
        if not (entities or chunks or documents or relations):
            lines.append(f"【知识图谱】未在知识图谱中检索到与“{target}”相关的内容。")

        # 10. 按总字符预算裁剪，避免把写作提示词撑爆
        budgeted: List[str] = []
        used = 0
        for line in lines:
            if used + len(line) > MAX_TOTAL_CHARS:
                budgeted.append("……（受上下文长度限制，其余检索结果已省略）")
                break
            budgeted.append(line)
            used += len(line)
        return budgeted, citations
    finally:
        # 节点每次执行都会新建连接池（事件循环隔离），退出时务必释放
        closer = getattr(kg, "aclose", None)
        if callable(closer):
            try:
                await closer()
            except Exception as exc:  # 关闭失败不应覆盖检索结果
                print(f"【知识图谱检索】连接释放失败：{exc}")


def _run_sync(coroutine: Any) -> Any:
    """在同步节点里执行协程。

    没有运行中的事件循环时直接 ``asyncio.run``；已经处在事件循环里（例如上层用
    ``graph.ainvoke``）时放到独立线程的新循环里跑，避免 "coroutine was never awaited"。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coroutine).result()


def _merge_content(existing: Sequence[str], incoming: Sequence[str]) -> List[str]:
    """把新结果并入已有 retrieved_content，按行去重且保持原有顺序。"""
    merged: List[str] = [str(item) for item in (existing or [])]
    seen = set(merged)
    for line in incoming:
        text = str(line)
        if text and text not in seen:
            merged.append(text)
            seen.add(text)
    return merged


def _collect_citations(documents: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """整理"可引用文档"清单：完整名称 + 图谱标题（可能只是简称）+ 路径。"""
    citations: List[Dict[str, Any]] = []
    seen = set()
    for doc_id, item in documents.items():
        full_name = str(item.get("full_name") or "").strip()
        if not full_name or full_name in seen:
            continue
        seen.add(full_name)
        citations.append(
            {
                "id": str(doc_id),
                "full_name": full_name,
                "title": _title_hint(item.get("title"), full_name),
                "path": _clean_label(item.get("path")),
            }
        )
    return citations


def _merge_citations(
    existing: Sequence[Any], incoming: Sequence[Any]
) -> List[Dict[str, Any]]:
    """把本次的引用清单并入 state，按完整文件名去重。"""
    merged = [dict(item) for item in (existing or []) if isinstance(item, dict)]
    seen = {str(item.get("full_name") or "").strip() for item in merged}
    for item in incoming or []:
        if not isinstance(item, dict):
            continue
        full_name = str(item.get("full_name") or "").strip()
        if full_name and full_name not in seen:
            merged.append(dict(item))
            seen.add(full_name)
    return merged


async def _resolve_document_names(
    kg: RemoteKGTool,
    documents: Dict[str, Dict[str, Any]],
    doc_ids: Sequence[Any],
) -> None:
    """为只带 document_id 的分块补查所属文档，拿到完整文件名（并发、失败即跳过）。"""
    pending: List[str] = []
    for raw in doc_ids:
        doc_id = str(raw or "").strip()
        if not doc_id or doc_id in documents or doc_id in pending:
            continue
        pending.append(doc_id)
    pending = pending[:MAX_DOC_NAME_LOOKUPS]
    if not pending:
        return
    payloads = await asyncio.gather(
        *(kg.get_node(doc_id, max_chars=200, include_related=False) for doc_id in pending),
        return_exceptions=True,
    )
    for doc_id, payload in zip(pending, payloads):
        if isinstance(payload, BaseException):
            if not isinstance(payload, RemoteKGNotFoundError):
                print(f"【知识图谱检索】补查文档 {doc_id} 失败：{payload}")
            continue
        node = payload.get("node") or {}
        properties = node.get("properties") or {}
        _add_document(
            documents,
            {
                "id": doc_id,
                "title": properties.get("title") or node.get("name") or "",
                "path": properties.get("path") or "",
                "chunk_count": properties.get("chunk_count"),
            },
        )


def create_kg_retrieve_node(llm: Any, kg_tool: Optional[RemoteKGTool]):
    """创建知识图谱检索节点。

    :param llm: 用于规划检索过程的对话模型；传 ``None`` 时走确定性兜底计划
        （直接拿 ``retrieve_target`` 做关键词 + 语义检索并展开一跳）
    :param kg_tool: 远程知识图谱客户端实例（:class:`RemoteKGTool`），
        协议见 ``retrieve_protocol.md``；``None`` 时节点直接报错
    :return: 节点函数 ``kg_retrive(state) -> state``
    """

    def kg_retrive(state: AgentState) -> AgentState:
        messages = list(state.get("messages") or [])
        params = dict(state.get("retrieve_params") or {})
        user_text = get_last_user_text(messages).strip()

        # 检索目标优先用上层规划给出的 retrieve_target，其次取工具调用参数与用户原话
        target = (state.get("retrieve_target") or "").strip()
        if not target:
            target = str(params.get("query") or "").strip()
        if not target:
            target = user_text
        if not target:
            error = "知识图谱检索失败：缺少检索目标（retrieve_target、retrieve_params 与用户输入均为空）"
            print(f"[知识图谱检索错误] {error}")
            return {**state, "state": "error", "error": error}
        if kg_tool is None:
            error = "知识图谱检索失败：未配置远程知识图谱客户端（create_kg_retrieve_node 的第二个参数为空）"
            print(f"[知识图谱检索错误] {error}")
            return {**state, "state": "error", "error": error}

        print("=" * 20, "开始知识图谱检索，目标：", target, "=" * 20)
        conversation = _conversation_text(messages)
        try:
            lines, citations = _run_sync(
                _run_kg_search(
                    kg_tool,
                    llm,
                    target=target,
                    conversation=conversation,
                    user_text=user_text,
                    user_intent=str(state.get("user_intent") or "new"),
                )
            )
        except (RemoteKGError, KGRetrievalError) as exc:
            error = f"知识图谱检索失败：{exc}"
            print(f"[知识图谱检索错误] {error}")
            return {**state, "state": "error", "error": error}
        except Exception as exc:  # 编码问题、事件循环问题等非协议错误同样直接返回
            error = f"知识图谱检索失败：{type(exc).__name__}: {exc}"
            print(f"[知识图谱检索错误] {error}")
            return {**state, "state": "error", "error": error}

        if not lines:
            lines = [f"【知识图谱】未在知识图谱中检索到与“{target}”相关的内容。"]

        merged = _merge_content(state.get("retrieved_content") or [], lines)
        merged_citations = _merge_citations(state.get("document_citations") or [], citations)
        # Skill 的覆盖评估与引用验收读取 evidence_records；保留远程检索已有的来源标记。
        # 只记录新增的事实行，不把文档目录或“未找到”提示当成证据。
        evidence_records = list(state.get("evidence_records") or [])
        existing_lines = set(state.get("retrieved_content") or [])
        for line in merged:
            if line in existing_lines or not line.startswith(("【原文】", "【分块】", "【实体】", "【关系】", "【路径】")):
                continue
            sources = [
                item["full_name"] for item in citations
                if item.get("full_name") and f"《{item['full_name']}》" in line
            ]
            evidence_records.append({
                "source_type": "knowledge",
                "source": sources[0] if sources else "",
                "sources": sources,
                "query": target,
                "snippet": line[:300],
            })
        existing_count = len(state.get("retrieved_content") or [])
        print(
            f"【知识图谱检索】新增 {len(merged) - existing_count} 条结果，累计 {len(merged)} 条；"
            f"可引用文档 {len(merged_citations)} 篇"
        )
        return {
            **state,
            "retrieved_content": merged,
            "document_citations": merged_citations,
            "evidence_records": evidence_records,
        }

    return kg_retrive
