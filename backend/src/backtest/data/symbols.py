from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CatalogSymbol:
    code: str
    name: str
    stock_type: str
    aliases: tuple[str, ...] = ()


POPULAR_US_SYMBOLS: tuple[CatalogSymbol, ...] = (
    # Core ETFs
    CatalogSymbol("US.SPY", "SPDR S&P 500 ETF", "ETF", ("标普500", "标普", "大盘")),
    CatalogSymbol(
        "US.QQQ", "Invesco QQQ Trust", "ETF", ("纳指100", "纳指", "纳斯达克")
    ),
    CatalogSymbol("US.IWM", "iShares Russell 2000 ETF", "ETF", ("罗素2000", "小盘")),
    CatalogSymbol("US.DIA", "SPDR Dow Jones ETF", "ETF", ("道指", "道琼斯")),
    CatalogSymbol("US.VOO", "Vanguard S&P 500 ETF", "ETF", ("标普500", "先锋标普")),
    CatalogSymbol("US.VTI", "Vanguard Total Stock Market ETF", "ETF", ("全美股",)),
    CatalogSymbol(
        "US.TQQQ", "ProShares UltraPro QQQ", "ETF", ("三倍做多纳指", "3倍纳指")
    ),
    CatalogSymbol("US.SQQQ", "ProShares UltraPro Short QQQ", "ETF", ("三倍做空纳指",)),
    CatalogSymbol(
        "US.SOXL",
        "Direxion Daily Semiconductor Bull 3X",
        "ETF",
        ("三倍半导体", "半导体"),
    ),
    CatalogSymbol("US.SMH", "VanEck Semiconductor ETF", "ETF", ("半导体", "芯片")),
    CatalogSymbol("US.XLK", "Technology Select Sector SPDR", "ETF", ("科技板块",)),
    CatalogSymbol("US.XLF", "Financial Select Sector SPDR", "ETF", ("金融板块",)),
    CatalogSymbol("US.XLE", "Energy Select Sector SPDR", "ETF", ("能源板块",)),
    CatalogSymbol("US.GLD", "SPDR Gold Shares", "ETF", ("黄金",)),
    CatalogSymbol("US.SLV", "iShares Silver Trust", "ETF", ("白银",)),
    CatalogSymbol(
        "US.TLT", "iShares 20+ Year Treasury Bond ETF", "ETF", ("美债", "长债")
    ),
    CatalogSymbol("US.IBIT", "iShares Bitcoin Trust ETF", "ETF", ("比特币", "BTC")),
    CatalogSymbol("US.ARKK", "ARK Innovation ETF", "ETF", ("木头姐", "创新")),
    CatalogSymbol(
        "US.KWEB", "KraneShares CSI China Internet ETF", "ETF", ("中概互联", "中概")
    ),
    # Mega-cap & Popular US Stocks
    CatalogSymbol("US.AAPL", "Apple Inc.", "STOCK", ("苹果",)),
    CatalogSymbol("US.MSFT", "Microsoft Corp.", "STOCK", ("微软",)),
    CatalogSymbol("US.NVDA", "NVIDIA Corp.", "STOCK", ("英伟达", "芯片", "AI")),
    CatalogSymbol("US.AMZN", "Amazon.com Inc.", "STOCK", ("亚马逊",)),
    CatalogSymbol("US.GOOGL", "Alphabet Inc. Class A", "STOCK", ("谷歌", "Google")),
    CatalogSymbol("US.META", "Meta Platforms Inc.", "STOCK", ("脸书", "Facebook")),
    CatalogSymbol("US.TSLA", "Tesla Inc.", "STOCK", ("特斯拉",)),
    CatalogSymbol(
        "US.BRK.B", "Berkshire Hathaway Class B", "STOCK", ("伯克希尔", "巴菲特")
    ),
    CatalogSymbol("US.AVGO", "Broadcom Inc.", "STOCK", ("博通", "芯片")),
    CatalogSymbol("US.TSM", "Taiwan Semiconductor ADR", "STOCK", ("台积电", "芯片")),
    CatalogSymbol("US.AMD", "Advanced Micro Devices", "STOCK", ("超威", "芯片")),
    CatalogSymbol("US.INTC", "Intel Corp.", "STOCK", ("英特尔",)),
    CatalogSymbol("US.NFLX", "Netflix Inc.", "STOCK", ("奈飞", "网飞")),
    CatalogSymbol("US.ORCL", "Oracle Corp.", "STOCK", ("甲骨文",)),
    CatalogSymbol("US.CRM", "Salesforce Inc.", "STOCK", ("赛富时",)),
    CatalogSymbol("US.PLTR", "Palantir Technologies", "STOCK", ("帕兰提尔", "AI")),
    CatalogSymbol("US.COIN", "Coinbase Global Inc.", "STOCK", ("加密货币",)),
    CatalogSymbol("US.MSTR", "MicroStrategy Inc.", "STOCK", ("微策略", "比特币")),
    CatalogSymbol("US.JPM", "JPMorgan Chase & Co.", "STOCK", ("摩根大通",)),
    CatalogSymbol("US.V", "Visa Inc.", "STOCK", ("维萨",)),
    CatalogSymbol("US.MA", "Mastercard Inc.", "STOCK", ("万事达",)),
    CatalogSymbol("US.LLY", "Eli Lilly and Co.", "STOCK", ("礼来", "医药")),
    CatalogSymbol("US.UNH", "UnitedHealth Group", "STOCK", ("联合健康",)),
    CatalogSymbol("US.WMT", "Walmart Inc.", "STOCK", ("沃尔玛",)),
    CatalogSymbol("US.COST", "Costco Wholesale Corp.", "STOCK", ("好市多", "开市客")),
    CatalogSymbol("US.XOM", "Exxon Mobil Corp.", "STOCK", ("埃克森美孚", "石油")),
    CatalogSymbol(
        "US.BABA", "Alibaba Group ADR", "STOCK", ("阿里巴巴", "阿里", "中概")
    ),
    CatalogSymbol("US.PDD", "PDD Holdings ADR", "STOCK", ("拼多多", "中概")),
    CatalogSymbol("US.JD", "JD.com Inc. ADR", "STOCK", ("京东", "中概")),
    CatalogSymbol("US.NIO", "NIO Inc. ADR", "STOCK", ("蔚来", "中概")),
    CatalogSymbol("US.FUTU", "Futu Holdings ADR", "STOCK", ("富途", "富途控股")),
)

CATALOG_BY_CODE: dict[str, CatalogSymbol] = {
    item.code: item for item in POPULAR_US_SYMBOLS
}


def normalize_us_symbol(raw: str) -> str:
    cleaned = raw.strip().upper()
    if not cleaned:
        return ""
    if cleaned.startswith("US."):
        return cleaned
    return f"US.{cleaned}"


def search_catalog(query: str, *, limit: int = 20) -> list[CatalogSymbol]:
    needle = query.strip().lower()
    if not needle:
        return list(POPULAR_US_SYMBOLS[:limit])
    bare = needle.removeprefix("us.")
    scored: list[tuple[int, CatalogSymbol]] = []
    for item in POPULAR_US_SYMBOLS:
        ticker = item.code.removeprefix("US.").lower()
        code_l = item.code.lower()
        name_l = item.name.lower()
        aliases_l = [alias.lower() for alias in item.aliases]
        if ticker == bare or code_l == needle:
            score = 0
        elif ticker.startswith(bare) or code_l.startswith(needle):
            score = 1
        elif any(alias == needle for alias in aliases_l):
            score = 2
        elif any(needle in alias for alias in aliases_l) or needle in name_l:
            score = 3
        elif bare in ticker:
            score = 4
        else:
            continue
        scored.append((score, item))
    scored.sort(key=lambda pair: (pair[0], pair[1].code))
    return [item for _, item in scored[:limit]]
