# 引用整理报告

- case_id：manuscript
- 稿件：1375 字 / 18 句
- 文献：7 条（引用 5 条，未引用 2 条）
- 样式：numeric；目标规范：gbt7714-2015
- 摘要：共 7 条文献、9 处引用；插入 1 处，去重 1 组，文献表重建 5 条；6 处论断对应关系需人工复核，1 条存在可疑字段。

## 改动

- insert-citation：1 处
- rebuild-reference-list：1 处
- renumber-citation：8 处

## 来源核验

- li2022：unverified（无 DOI/URL，离线无法核验真实性）
- gilmer2017：unverified（无 DOI/URL，离线无法核验真实性）
- goodfellow2016：unverified（无 DOI/URL，离线无法核验真实性）
- fake2023：suspect（DOI 使用了示例/测试前缀，疑似占位）

## 论断—来源对应

- p003.s01 → gilmer2017：no_overlap（heuristic，与条目词面覆盖 0.00）
- p003.s02 → goodfellow2016：no_overlap（heuristic，与条目词面覆盖 0.00）
- p003.s03 → zhang2021：partial_overlap（heuristic，词面覆盖 0.33）
- p003.s04 → li2022：weak_overlap（agent，综述覆盖图神经网络主题，但“较少讨论可复核性”这一判断需要人工确认）
- p005.s02 → zhang2021：strong_overlap（heuristic，词面覆盖 0.86）
- p006.s01 → zhang2021：partial_overlap（heuristic，词面覆盖 0.25）
- p008.s01 → chen2016：weak_overlap（heuristic，词面覆盖仅 0.14）
- p008.s02 → zhang2021：no_overlap（heuristic，与条目词面覆盖 0.00）
- p009.s01 → chen2016：no_overlap（heuristic，与条目词面覆盖 0.00）

## 不确定与限制

- 论断 p003.s01 与所引 gilmer2017：no_overlap（与条目词面覆盖 0.00）
- 论断 p003.s02 与所引 goodfellow2016：no_overlap（与条目词面覆盖 0.00）
- 论断 p003.s04 与所引 li2022：weak_overlap（综述覆盖图神经网络主题，但“较少讨论可复核性”这一判断需要人工确认）
- 论断 p008.s01 与所引 chen2016：weak_overlap（词面覆盖仅 0.14）
- 论断 p008.s02 与所引 zhang2021：no_overlap（与条目词面覆盖 0.00）
- 论断 p009.s01 与所引 chen2016：no_overlap（与条目词面覆盖 0.00）
- 条目 fake2023 存在核验问题：
- 文献库中 2 条未被正文引用（已从文献表移除，可按需保留）

## 自检

- 通过：是
