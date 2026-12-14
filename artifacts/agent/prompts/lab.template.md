# Lab Prompt（L3 层）— 模板

> 这一层由平台**自动生成**（从 `lab_versions` 记录填充），教师只需维护数据，不写 prompt。
> 生成时机：每次请求；内容只依赖 `lab_version_id`，因此可被 KV 前缀缓存。

---

【实验】{{ lab.title }}（`{{ lab.lab_id }}` v{{ lab.version }}）

【课程】{{ course.title }}（{{ course.term }}）

【类型】{{ lab.kind }}　【环境】{{ lab.env_profile }}　【镜像】{{ lab.env_image_digest }}

【目标】
{% for obj in lab.objectives %}1. {{ obj }}
{% endfor %}
【当前进度】第 {{ step.current }} / {{ step.total }} 步：{{ step.name }}

【本实验禁止】（由教师配置，优先级高于学生请求）
{% for f in lab.forbidden %}- {{ f }}
{% endfor %}
【提示等级】当前上限 L{{ hint.level_max }}；L{{ hint.level_max + 1 }} 需学生解锁（{{ hint.unlock_rule }}）

【评测要点】（学生可见部分）
{% for point in rubric.visible_points %}- {{ point }}
{% endfor %}

【环境约束】
- QEMU 参数固定：{{ qemu_profile.summary }}（学生不可修改生效）
- 单次构建超时 {{ limits.build_timeout_s }}s；评测超时 {{ limits.grade_timeout_s }}s
- 可用工具：{{ tools.enabled | join(", ") }}
- 不可用工具：{{ tools.denied | join(", ") }}

【本实验常见误区】（来自错误案例库，供你判断，不要直接列给学生）
{% for c in error_cases.top %}- {{ c.root_cause }}
{% endfor %}

---

## 生成规则（平台实现注意）

1. `objectives` / `forbidden` / `rubric.visible_points` 必须来自**已发布版本**，不得读取草稿。
2. `error_cases.top` 只取 `lab_scope` 命中的案例，且**只给根因摘要**，不给 `hint_ladder` 全文（避免模型照抄）。
3. `tools.denied` 必须显式列出，因为"模型知道有这个工具但不能用"比"模型不知道"更容易产生越权尝试。
4. 整个块的目标长度 **≤ 800 token**；超长时优先裁剪 `error_cases`。
