"""刀4（cobsquay-04）填充回绕 · 确认窗禁并。

唯一当班口径（单选，见 :mod:`cobsquay.wrap.service`）：
乙路径 B_draft_adjudicate —— 回绕声称到达即 fail-closed（确认窗零增、
正式吊次册零增），回绕段进拒帧廊草稿；裁定后仅把未回绕的合法吊具段
保留一次。甲路径要求的「到达双零」是本口径到达时刻的不变量。

本包内所有表面（刀4 probe、/api/wrap/*、沙箱卡片、拒帧廊草稿、册面条）
共用 :func:`cobsquay.wrap.analyzer.analyze_stream` 的同一份裁定。
"""

POLICY_ID = "B_draft_adjudicate"
POLICY_LABEL = "乙路径 · 回绕段入拒帧廊草稿，裁定后仅保留未回绕合法吊具段（单选口径）"

FLAG_HALT_ZERO = "A_halt_zero"  # 仅作文档对照，系统不实现、不可切换
