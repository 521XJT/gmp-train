# -*- coding: utf-8 -*-
"""离题前置拦截：在检索/模型之前识别明显不属于 GMP 培训的问题。"""
import re

OFF_TOPIC = re.compile(
    r"天气|下雨|气温|外卖|餐厅|美食|吃饭|吃什么|股票|基金|彩票|足球|篮球|电影|电视剧|小说|写诗|旅游|机票|酒店|"
    r"星座|算命|新闻|政治|选举|恋爱|情感|写代码|编程作业|翻译|写论文|作业代写|推荐.*(歌|电影|餐厅)"
)


def is_off_topic(message: str) -> bool:
    text = re.sub(r"\s+", "", message or "")
    return bool(OFF_TOPIC.search(text))


def boundary_reply() -> str:
    return ("这不在药培通的文件与培训范围内。我只能在已入库的 GMP 文件、题库、考核、台账和版本差异里回答；"
            "如果是文件里的内容，请直接问条款或条款里的要求。")