# -*- coding: utf-8 -*-
"""自動校對第一期：只用程式比對原文與譯文（不花 API 額度）。結果是「待確認清單」，不自動改譯文。"""
from __future__ import annotations
import hashlib
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from .mdtext import fold_images
from .review import Book, page_text, replace_text
from .terms import found_terms
from .util import load_json, save_json

KINDS = {"number": "數字", "term": "術語", "forbidden": "禁用譯名", "missing": "漏譯",
         "format": "格式", "simplified": "簡體字", "skipped": "未檢查"}
CHECKS = {"number": "數字比對", "term": "術語一致與禁用譯名", "missing": "漏譯", "format": "簡體字與格式"}

# 常見的「只在簡體出現」字元 → 繁體（排除后、里、面、只、复等兩邊都用或一對多的字）
_PAIRS = (
    "们們 这這 为為 来來 时時 说說 对對 会會 国國 过過 还還 进進 种種 应應 开開 关關 现現 实實 点點 动動 无無 经經 问問 间間 长長 见見 车車 书書 "
    "东東 马馬 门門 风風 飞飛 页頁 规規 则則 标標 题題 类類 数數 据據 伤傷 击擊 战戰 术術 属屬 级級 试試 护護 装裝 备備 药藥 剂劑 灵靈 兽獸 龙龍 "
    "队隊 员員 职職 业業 务務 势勢 变變 场場 处處 图圖 阅閱 读讀 写寫 语語 译譯 话話 请請 让讓 认認 识識 买買 卖賣 钱錢 银銀 铁鐵 钟鐘 灯燈 烟煙 "
    "热熱 爱愛 气氣 汤湯 测測 调調 设設 计計 记記 录錄 证證 组組 织織 网網 络絡 续續 绝絕 统統 约約 红紅 绿綠 线線 练練 终終 结結 给給 体體 专專 "
    "单單 产產 与與 严嚴 两兩 丧喪 乐樂 习習 乱亂 争爭 亚亞 亲親 从從 价價 众眾 优優 传傳 伟偉 兰蘭 兴興 养養 农農 决決 况況 减減 凭憑 创創 删刪 "
    "别別 剑劍 办辦 区區 医醫 华華 协協 卫衛 却卻 厅廳 压壓 县縣 参參 双雙 叶葉 号號 吗嗎 听聽 启啟 响響 园園 围圍 块塊 坏壞 声聲 壳殼 够夠 头頭 "
    "夺奪 奋奮 妇婦 妈媽 孙孫 学學 宁寧 宝寶 审審 宫宮 寻尋 导導 将將 尔爾 尘塵 尝嘗 层層 岁歲 岛島 币幣 师師 帐帳 带帶 帮幫 广廣 庄莊 庆慶 库庫 "
    "庙廟 废廢 异異 弃棄 张張 弹彈 归歸 当當 彻徹 径徑 总總 恶惡 悬懸 惊驚 惧懼 惨慘 惯慣 愿願 戏戲 户戶 扑撲 扩擴 扫掃 扬揚 扰擾 抚撫 抢搶 报報 "
    "拟擬 拥擁 择擇 挂掛 挡擋 挤擠 挥揮 损損 换換 掷擲 摄攝 摆擺 摇搖 敌敵 断斷 旧舊 显顯 晓曉 暂暫 机機 杀殺 杂雜 权權 条條 极極 构構 枪槍 柜櫃 "
    "栏欄 树樹 样樣 桥橋 档檔 梦夢 检檢 楼樓 欢歡 欧歐 残殘 毁毀 毕畢 汉漢 沟溝 没沒 泪淚 泽澤 洁潔 浅淺 浆漿 浇澆 济濟 浓濃 涂塗 涛濤 润潤 涨漲 "
    "渐漸 渔漁 温溫 湾灣 湿濕 满滿 滚滾 灭滅 灾災 炼煉 烂爛 烛燭 烦煩 烧燒 焕煥 爷爺 牵牽 牺犧 状狀 犹猶 独獨 狮獅 猎獵 猫貓 献獻 环環 玛瑪 电電 "
    "画畫 畅暢 疗療 疯瘋 盐鹽 监監 盖蓋 盗盜 盘盤 矿礦 码碼 砖磚 础礎 确確 碍礙 礼禮 祸禍 离離 积積 称稱 税稅 稳穩 穷窮 窃竊 竖豎 竞競 笔筆 笼籠 "
    "筑築 签簽 简簡 粮糧 紧緊 纠糾 纪紀 纯純 纳納 纷紛 纸紙 纹紋 细細 绍紹 绑綁 绘繪 维維 综綜 编編 缓緩 缘緣 缩縮 罗羅 罚罰 罢罷 联聯 聪聰 肃肅 "
    "肠腸 肤膚 肿腫 胁脅 胆膽 胜勝 脉脈 脑腦 脚腳 脱脫 脸臉 舰艦 舱艙 艰艱 艺藝 节節 苍蒼 苏蘇 荐薦 荡蕩 荣榮 莱萊 获獲 营營 萨薩 蓝藍 虑慮 虫蟲 "
    "虽雖 蚀蝕 蛮蠻 补補 衬襯 袭襲 观觀 视視 览覽 觉覺 触觸 订訂 讨討 训訓 议議 讯訊 讲講 许許 论論 访訪 评評 诅詛 诈詐 诉訴 词詞 诗詩 诚誠 详詳 "
    "诡詭 询詢 该該 误誤 诱誘 诸諸 诺諾 课課 谁誰 谅諒 谈談 谋謀 谎謊 谓謂 谜謎 谢謝 谦謙 谨謹 谱譜 贝貝 负負 贡貢 财財 责責 贤賢 败敗 货貨 质質 "
    "贩販 贪貪 贫貧 购購 贯貫 贱賤 贵貴 贷貸 贸貿 费費 贺賀 贼賊 资資 赋賦 赌賭 赎贖 赏賞 赐賜 赔賠 赖賴 赚賺 赛賽 赠贈 赢贏 赶趕 趋趨 跃躍 践踐 "
    "轨軌 军軍 轰轟 转轉 轮輪 软軟 轻輕 载載 较較 辅輔 辆輛 辈輩 辉輝 输輸 辞辭 辩辯 边邊 达達 迁遷 迈邁 运運 远遠 违違 连連 迟遲 适適 选選 逊遜 "
    "递遞 逻邏 遗遺 邮郵 邻鄰 酱醬 释釋 鉴鑒 针針 钉釘 钓釣 钢鋼 钥鑰 钩鉤 钮鈕 铃鈴 铅鉛 铜銅 铲鏟 链鏈 销銷 锁鎖 锅鍋 锋鋒 锐銳 错錯 锚錨 锤錘 "
    "锦錦 键鍵 锯鋸 锻鍛 镇鎮 镜鏡 闪閃 闭閉 闯闖 闲閒 闷悶 闹鬧 闻聞 阁閣 阔闊 阳陽 阴陰 阵陣 阶階 际際 陆陸 陈陳 险險 隐隱 随隨 难難 雾霧 静靜 "
    "韧韌 韵韻 顶頂 项項 顺順 须須 顽頑 顾顧 顿頓 预預 领領 颈頸 频頻 颗顆 颜顏 额額 颠顛 颤顫 飘飄 饥飢 饭飯 饮飲 饰飾 饱飽 饲飼 饵餌 饼餅 饿餓 "
    "馆館 驭馭 驯馴 驱驅 驳駁 驶駛 驻駐 驾駕 骂罵 骄驕 骇駭 验驗 骑騎 骗騙 骚騷 骤驟 鱼魚 鲁魯 鲜鮮 鲸鯨 鸟鳥 鸡雞 鸣鳴 鸦鴉 鸭鴨 鹤鶴 鹰鷹 麦麥 "
    "黄黃 齐齊 齿齒 龄齡 龟龜 "
)
SIMPLIFIED = {p[0]: p[1] for p in _PAIRS.split()}

_CN_DIGIT = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"兩": 2, "〇": 0}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000, "萬": 10000}
_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())} | {
    "once": 1, "twice": 2, "single": 1, "double": 2, "first": 1, "second": 2, "third": 3, "dozen": 12}
_NUM = re.compile(r"\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)*")  # 逗號只認千分位


def _cn_value(run: str) -> int:
    total = section = digit = 0
    for c in run:
        if c in _CN_DIGIT:
            digit = _CN_DIGIT[c]
        else:
            unit = _CN_UNIT[c]
            if unit == 10000:
                total, section, digit = total + (section + digit) * unit, 0, 0
            else:
                section, digit = section + (digit or 1) * unit, 0
    return total + section + digit


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"(?m)^\s*\d+[.)]\s+", "", text)  # 清單編號不算內容數字


def _digits(text: str) -> Counter:
    values = (m.group().replace(",", "") for m in _NUM.finditer(text))
    return Counter(str(int(v)) if v.isdigit() else v for v in values)  # p. 02 與 p.2 視為相同


def source_numbers(source: str, page: int) -> Counter:
    lines = [x for x in source.split("\n")
             if not (x.strip().isdigit() and abs(int(x.strip()) - page) <= 8)]  # 頁碼
    return _digits(_clean("\n".join(lines)))


def compare_numbers(source: str, translation: str, page: int):
    """回傳 (譯文少掉的, 譯文多出的)。中文數字與英文數字詞只用來抵銷，避免誤報。"""
    src, text = source_numbers(source, page), _clean(translation)
    tgt = _digits(text)
    chinese = Counter(str(_cn_value(m.group())) for m in re.finditer(r"[零〇一二兩三四五六七八九十百千萬]+", text))
    words = Counter(str(_WORDS[w]) for w in re.findall(r"[a-z]+", source.lower()) if w in _WORDS)
    missing = src - tgt - chinese
    extra = tgt - src - words
    return sorted(missing.elements()), sorted(extra.elements())


def _around(text: str, needle: str, width: int = 60) -> str:
    """找不到時回傳開頭；找到時回傳前後文。"""
    i = text.lower().find(needle.lower()) if needle else -1
    if i < 0:
        return text[:width * 4]
    return ("…" if i > width else "") + text[max(0, i - width): i + len(needle) + width]


def _issue(page: int, kind: str, message: str, src: str = "", tgt: str = "", fix: Optional[list] = None) -> dict:
    key = f"{page}|{kind}|{message}"
    return {"id": hashlib.sha1(key.encode("utf-8")).hexdigest()[:12], "page": page, "type": kind,
            "message": message, "source": src, "target": tgt, "fix": fix}


def check_page(page: int, source: str, translation: str, glossary: Dict[str, str],
               forbidden: Dict[str, List[str]], enabled) -> List[dict]:
    out: List[dict] = []
    plain = re.sub(r"<!--.*?-->", "", fold_images(translation, []), flags=re.S)
    plain = re.sub(r"內嵌圖片#\d+（\d+ KB，已摺疊）|https?://[^\s)>]+", "", plain)
    has_source = len(source.strip()) >= 20
    if not has_source and ({"number", "term"} & set(enabled)) and plain.strip():
        out.append(_issue(page, "skipped", "原文沒有文字層，數字與術語未檢查", "", plain[:200]))

    if "number" in enabled and has_source:
        lost, more = compare_numbers(source, plain, page)
        if lost or more:
            msg = "；".join(x for x in (f"譯文少了 {', '.join(lost[:8])}" if lost else "",
                                        f"譯文多了 {', '.join(more[:8])}" if more else "") if x)
            out.append(_issue(page, "number", msg, _around(source, (lost or [""])[0]),
                              _around(plain, (more or [""])[0])))
    if "term" in enabled:
        if has_source:
            for term in found_terms(source, glossary):
                zh = glossary[term]
                if zh and zh not in plain and term not in plain:
                    out.append(_issue(page, "term", f"{term} 應譯為「{zh}」，本頁譯文沒有出現",
                                      _around(source, term), plain[:240]))
        for good, bads in forbidden.items():
            for bad in bads:
                # 禁用詞是指定譯名的一部分時（例如 法術 與 法術位），先遮掉指定譯名再找
                if bad and bad in plain.replace(good, "\0"):
                    out.append(_issue(page, "forbidden", f"出現禁用譯名「{bad}」（應為「{good}」）",
                                      "", _around(plain, bad), [bad, good] if good not in bad and bad not in good else None))
    if "missing" in enabled:
        for para in re.split(r"\n\s*\n", plain):
            words = re.findall(r"[A-Za-z]{2,}", para)
            if len(words) >= 12 and len(words) * 2 > len(re.findall(r"[\u4e00-\u9fff]", para)):
                out.append(_issue(page, "missing", f"疑似未翻的英文段落（{words[0]} {words[1]}…）",
                                  _around(source, words[0]), para[:300]))
        english = len(re.findall(r"[A-Za-z]+", source))
        chinese = len(re.findall(r"[\u4e00-\u9fff]", plain))
        if english >= 80 and chinese < english * 0.5:
            out.append(_issue(page, "missing", f"譯文偏短（原文約 {english} 個英文詞，譯文 {chinese} 個中文字）",
                              source[:300], plain[:300]))
    if "format" in enabled:
        for c in sorted({c for c in plain if c in SIMPLIFIED}):
            out.append(_issue(page, "simplified", f"簡體字「{c}」（應為「{SIMPLIFIED[c]}」）", "",
                              _around(plain, c, 20), [c, SIMPLIFIED[c]]))
        table: list = []
        for line in plain.split("\n") + [""]:
            if line.lstrip().startswith("|"):
                table.append(line)
                continue
            widths = {len(re.findall(r"(?<!\\)\|", x.strip().strip("|"))) for x in table}
            if len(widths) > 1:
                out.append(_issue(page, "format", "表格各列欄數不一致", "", "\n".join(table[:8])))
            table = []
    return out


class Proofreader:
    """一本書的校對設定、忽略清單與檢查。設定存在該書資料夾的 proofread.json。"""

    def __init__(self, folder: Path):
        self.book = Book(folder)
        self.path = self.book.folder / "proofread.json"

    def settings(self) -> dict:
        data = load_json(self.path, {})
        data = data if isinstance(data, dict) else {}
        return {"checks": data.get("checks", list(CHECKS)), "forbidden": data.get("forbidden", {}),
                "ignored": data.get("ignored", [])}

    def save_settings(self, **values) -> None:
        save_json(self.path, {**self.settings(), **values})

    def set_ignored(self, issue_id: str, ignored: bool) -> None:
        ids = set(self.settings()["ignored"])
        ids.add(issue_id) if ignored else ids.discard(issue_id)
        self.save_settings(ignored=sorted(ids))

    def run(self, pdf: Optional[Path], progress=lambda n, total: None) -> List[dict]:
        """只讀檔案，可在背景執行緒呼叫。"""
        if pdf:
            import pypdf
            reader = pypdf.PdfReader(str(pdf))
            total = len(reader.pages)
        else:
            reader, total = None, max(self.book.numbers(), default=0)
        cfg, glossary = self.settings(), self.book.glossary()
        issues: List[dict] = []
        previous = ""
        for n in range(1, total + 1):
            progress(n, total)
            try:
                source = (reader.pages[n - 1].extract_text() or "") if reader else ""
            except Exception:
                source = ""
            try:
                data = self.book.load(n)
            except ValueError as e:
                issues.append(_issue(n, "skipped", str(e)))
                continue
            text = page_text(data) if data else ""
            if not text.strip():
                if "missing" in cfg["checks"] and not data.get("skipped") and len(source.strip()) >= 80:
                    issues.append(_issue(n, "missing", "這一頁沒有譯文", source[:300]))
                previous = ""
                continue
            issues += check_page(n, source, text, glossary, cfg["forbidden"], cfg["checks"])
            if "format" in cfg["checks"]:
                head = re.sub(r"\s+", "", text)[:40]
                if len(head) >= 20 and head in re.sub(r"\s+", "", previous)[-200:]:
                    issues.append(_issue(n, "format", "開頭和上一頁結尾重複", previous[-200:], text[:200]))
            previous = text
        return issues

    def apply(self, issue: dict) -> bool:
        """套用建議：存成該頁的人工修訂（原譯保留，可在預覽與修訂復原）。"""
        if not issue.get("fix"):
            return False
        data = self.book.load(issue["page"])
        if not data:
            return False
        old, new = issue["fix"]
        return self.book.save(issue["page"], replace_text(page_text(data), old, new))
