def execute_capability_intro(query: str) -> str:
    normalized = str(query or "").strip()
    if _is_daily_briefing_explanation_question(normalized):
        return (
            "这是日报说明类问题，不触发发送。"
            "每日简报的质量标准是：优先纳入高信号的政策、监管、税务、牌照、广告、执法和重点市场事件；"
            "每条内容要能看到来源、时间和核心事实，并尽量区分事实、判断和不确定性；"
            "管理层版要先给一句结论和为什么重要，运营版要补充直接影响、跟进动作和原文链接。"
            "如果你要真正发送，可以明确说“发一下今天的日报”；如果只是评审内容，可以继续问“这条为什么进日报”。"
        )
    if _is_archive_usage_question(normalized):
        return (
            "可以查过往政策，但建议把问题说成“国家 + 时间范围 + 主题/用途”。"
            "例如：“尼日利亚过去一个月有哪些博彩政策动态？”、“按广告监管筛尼日利亚最近政策”，"
            "或“给管理层看坦桑尼亚近30天重点政策”。"
            "给运营和管理层查看时，推荐从政策事件库、来源证据库、国家时间线、管理层摘要视图和运营跟进视图里筛选；"
            "我可以说明查看方法和筛选维度，但不会透露数据库连接串、内部表结构或密钥。"
        )
    if _is_public_data_storage_question(normalized):
        if any(term in normalized for term in ("数据库还是知识库", "数据库或知识库", "存在数据库还是知识库", "存数据库还是知识库")):
            return (
                "两者都有。对外可以理解为“证据库 + 事件库 + 知识检索层”的组合："
                "公开来源的原文和链接会形成原文证据，清洗归一后沉淀为政策事件，"
                "再基于事件形成可复用的知识结论。问答时会从这些证据、事件和知识检索层里取材，"
                "再生成简报、事实回答或知识归纳。"
            )
        return (
            "这类政策信息不会只存在一处。公开新闻、监管公告和抓取到的原文会先进入原文证据；"
            "经过清洗、归一化和分析后，会形成可问答的政策事件与知识结论；"
            "问答时会从这些结构化事件、原文证据和知识底座里检索，再生成回答。"
            "给运营和管理层查看时，会同步到飞书多维表里的政策事件库、来源证据库、国家时间线、"
            "管理层摘要视图和运营跟进视图，方便按国家、时间、来源和跟进状态筛选查看。"
            "我可以说明数据流和使用方式，但不会在聊天里透露数据库连接串、服务器地址、密钥、"
            "内部表结构等敏感实现细节。"
        )
    if any(term in normalized for term in ("自我学习", "自我纠错", "记忆模式", "长期学习", "自动学习")):
        return (
            "当前不会自动自我学习或在后台自行改规则。"
            " 我会在单个线程里记住线程上下文，支持多轮追问；"
            " 也会基于当前证据做知识归纳，但这些都不是自动长期学习。"
            " 如果要优化回答，需要人工调整规则、提示词、数据源或测试基线。"
        )
    if "有什么区别" in normalized and "capability" in normalized and "overview" in normalized:
        return (
            "capability 说明的是这个 agent 能回答哪些问题；"
            "source type overview 说明的是当前接入了哪些类型的数据源。"
            "前者是能力范围，后者是来源结构概览。"
        )
    if "source inventory" in normalized:
        return (
            "支持 source inventory 类问题。"
            "你可以问监管机构清单、新闻源清单，或者先看数据源类型概览。"
        )
    if "监管机构" in normalized and "吗" in normalized:
        return (
            "支持监管机构查询。"
            "你可以直接问“肯尼亚有哪些监管机构”这类问题。"
        )
    if "新闻源" in normalized and "哪些国家" in normalized:
        return (
            "当前重点覆盖国家包括尼日利亚、肯尼亚、坦桑尼亚和乌干达；"
            "这些国家都支持新闻源清单查询。"
        )
    if any(term in normalized for term in ("覆盖哪些来源", "重点看哪些来源", "看哪里比较多", "看哪些来源")):
        return (
            "当前重点覆盖国家包括尼日利亚、肯尼亚、坦桑尼亚和乌干达；"
            "会结合监管机构、政府/立法、税务/金融以及可信媒体新闻源来回答问题。"
        )
    if any(term in normalized for term in ("哪些国家", "重点覆盖")):
        return (
            "当前重点覆盖国家包括尼日利亚、肯尼亚、坦桑尼亚和乌干达；"
            "支持这些国家的最新动态简报、核心事实提炼、知识结论、监管机构和新闻源查询。"
        )
    if "会怎么回答" in normalized:
        return (
            "如果你问某个重点国家的最新新闻，我会优先走最新动态简报路径；"
            "例如乌干达会按公开证据给出最新动态简报、核心事实或知识结论。"
        )
    return (
        "当前支持重点国家的博彩动态简报、事件事实问答、监管机构与数据源查询，以及公开安全的运行状态说明。"
        " 重点覆盖国家包括尼日利亚、肯尼亚、坦桑尼亚和乌干达。"
    )


def _is_public_data_storage_question(query: str) -> bool:
    if not query:
        return False
    system_subject = any(term in query for term in ("你", "系统", "agent", "数据", "政策信息", "政策数据", "这些数据"))
    storage_intent = any(term in query for term in ("存储", "保存", "存在", "放在", "数据流", "知识库", "证据库", "事件库"))
    return system_subject and storage_intent


def _is_archive_usage_question(query: str) -> bool:
    if not query:
        return False
    subject = any(term in query for term in ("政策", "新闻", "动态", "数据"))
    archive_terms = ("过往", "历史", "过去一个月", "过去一周", "近一个月", "近一周", "调出来", "调取")
    usage_terms = ("怎么问", "怎么查", "如何查", "如何查看", "查看", "筛", "筛选", "视图", "管理层")
    return subject and any(term in query for term in archive_terms) and any(term in query for term in usage_terms)


def _is_daily_briefing_explanation_question(query: str) -> bool:
    if not query:
        return False
    briefing_terms = ("今日简报", "每日简报", "日报", "daily briefing")
    if not any(term in query.casefold() for term in briefing_terms):
        return False
    explanation_terms = (
        "只解释",
        "解释",
        "说明",
        "功能",
        "支持什么",
        "质量标准",
        "标准",
        "不执行",
        "不要执行",
        "如何",
        "怎么",
        "为什么",
        "管理层版",
        "运营版",
        "read only",
        "explain",
    )
    return any(term in query.casefold() for term in explanation_terms)
