### 身份、会话与账号（12 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/admin/roles` | 200 | 通过 |
| GET | `/api/v1/admin/users` | 200 | 通过 |
| POST | `/api/v1/admin/users` | 201 | 通过 |
| PATCH | `/api/v1/admin/users/{user_id}` | 200 | 通过 |
| POST | `/api/v1/auth/change-password` | 200 | 通过 |
| POST | `/api/v1/auth/login` | 200 | 通过 |
| POST | `/api/v1/auth/logout` | 200 | 通过 |
| POST | `/api/v1/auth/refresh` | 200 | 通过 |
| GET | `/api/v1/healthz` | 200 | 通过 |
| GET | `/api/v1/me` | 200 | 通过 |
| POST | `/api/v1/users/{user_id}/reset-password` | 200 | 通过 |
| GET | `/healthz` | 200 | 通过 |

### 平台配置（2 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/admin/settings` | 200 | 通过 |
| PUT | `/api/v1/admin/settings` | 200 | 通过 |

### 环境档案（4 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/admin/env-profiles` | 200 | 通过 |
| POST | `/api/v1/admin/env-profiles` | 201 | 通过 |
| POST | `/api/v1/admin/env-profiles/{profile_id}/archive` | 200 | 通过 |
| GET | `/api/v1/env-profiles` | 200 | 通过 |

### 课程与名册（4 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/courses` | 200 | 通过 |
| POST | `/api/v1/courses` | 200 | 通过 |
| GET | `/api/v1/courses/{course_id}/roster` | 200 | 通过 |
| POST | `/api/v1/courses/{course_id}/roster/import` | 200 | 通过 |

### 题库（33 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/question-categories` | 200 | 通过 |
| GET | `/api/v1/questions` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions` | 200 | 通过 |
| DELETE | `/api/v1/questions/{question_id}/versions/{version}` | 200 | 通过 |
| GET | `/api/v1/questions/{question_id}/versions/{version}` | 200 | 通过 |
| PUT | `/api/v1/questions/{question_id}/versions/{version}` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions/{version}/archive` | 200 | 通过 |
| DELETE | `/api/v1/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| PATCH | `/api/v1/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| PUT | `/api/v1/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| DELETE | `/api/v1/questions/{question_id}/versions/{version}/cases/{test_id}` | 200 | 通过 |
| PUT | `/api/v1/questions/{question_id}/versions/{version}/cases/{test_id}` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions/{version}/golden-run` | 200 | 失败：goldenPassed=false |
| POST | `/api/v1/questions/{question_id}/versions/{version}/publish` | 200 | 阻塞：正常 golden 流程不可达 |
| PUT | `/api/v1/questions/{question_id}/versions/{version}/rubric` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions/{version}/validate` | 200 | 通过 |
| POST | `/api/v1/questions/import` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions` | 200 | 通过 |
| DELETE | `/api/v1/teacher/questions/{question_id}/versions/{version}` | 200 | 通过 |
| GET | `/api/v1/teacher/questions/{question_id}/versions/{version}` | 200 | 通过 |
| PUT | `/api/v1/teacher/questions/{question_id}/versions/{version}` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/archive` | 200 | 通过 |
| DELETE | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| PATCH | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| PUT | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| DELETE | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}` | 200 | 通过 |
| PUT | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/golden-run` | 200 | 失败：goldenPassed=false |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/publish` | 200 | 阻塞：正常 golden 流程不可达 |
| PUT | `/api/v1/teacher/questions/{question_id}/versions/{version}/rubric` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/validate` | 200 | 通过 |

### 作业（11 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/teacher/assignments` | 200 | 通过 |
| POST | `/api/v1/teacher/assignments` | 200 | 通过 |
| GET | `/api/v1/teacher/assignments/{assignment_id}` | 200 | 通过 |
| PUT | `/api/v1/teacher/assignments/{assignment_id}/due` | 200 | 通过 |
| POST | `/api/v1/teacher/assignments/{assignment_id}/publish` | 200 | 通过 |
| POST | `/api/v1/teacher/assignments/{assignment_id}/questions` | 200 | 通过 |
| DELETE | `/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}` | 200 | 通过 |
| PUT | `/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}` | 200 | 通过* |
| PUT | `/api/v1/teacher/assignments/{assignment_id}/schedule` | 200 | 通过 |
| GET | `/api/v1/teacher/regrade-batches/{batch_id}` | 200 | 通过* |
| POST | `/api/v1/teacher/regrade-batches/{batch_id}/retry` | 200 | 通过* |

### 作业与实验题（4 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/assignments` | 200 | 通过 |
| GET | `/api/v1/assignments/{assignment_id}` | 200 | 通过 |
| GET | `/api/v1/assignments/{assignment_id}/progress` | 200 | 通过* |
| GET | `/api/v1/assignments/{assignment_id}/questions/{aqid}` | 200 | 通过 |

### 实验会话与编译（8 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| POST | `/api/v1/assignment-questions/{aq_id}/sessions` | 200 | 通过 |
| GET | `/api/v1/internal/terminal-auth` | 204 | 异常：204 后连接重置 |
| DELETE | `/api/v1/sessions/{session_id}` | 200 | 通过 |
| GET | `/api/v1/sessions/{session_id}` | 200 | 通过 |
| POST | `/api/v1/sessions/{session_id}/compile` | 200 | 通过 |
| GET | `/api/v1/sessions/{session_id}/processes` | 200 | 通过 |
| POST | `/api/v1/sessions/{session_id}/resume` | 200 | 通过 |
| GET | `/api/v1/terminal/enter` | 303 | 通过 |

### 提交、判分与事件（8 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/grade-runs/{run_id}` | 200 | 通过* |
| POST | `/api/v1/submissions` | 202 | 通过* |
| GET | `/api/v1/submissions/{submission_id}` | 200 | 通过* |
| GET | `/api/v1/submissions/{submission_id}/events` | 200 | 通过* |
| GET | `/api/v1/teacher/submissions` | 200 | 通过* |
| POST | `/api/v1/teacher/submissions/{submission_id}/regrades` | 200 | 通过* |
| GET | `/api/v1/teacher/submissions/{submission_id}/snapshot` | 200 | 通过 |
| GET | `/api/v1/teacher/submissions/{submission_id}/source` | 200 | 通过 |

### 申诉（5 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/submissions/{submission_id}/appeals` | 200 | 通过 |
| POST | `/api/v1/submissions/{submission_id}/appeals` | 201 | 通过 |
| GET | `/api/v1/teacher/appeals` | 200 | 通过 |
| GET | `/api/v1/teacher/appeals/{appeal_id}` | 200 | 通过 |
| POST | `/api/v1/teacher/appeals/{appeal_id}` | 200 | 通过* |

### 成绩与调分（3 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/courses/{course_id}/my-grade` | 200 | 通过* |
| GET | `/api/v1/teacher/courses/{course_id}/gradebook` | 200 | 通过* |
| POST | `/api/v1/teacher/grade-adjustments` | 201 | 通过 |

### 导出（4 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| POST | `/api/v1/exports` | 202 | 通过 |
| GET | `/api/v1/exports/{export_id}` | 200 | 通过 |
| GET | `/api/v1/exports/{export_id}/download` | 200 | 通过 |
| POST | `/api/v1/exports/{export_id}/retry` | 200 | 通过 |

### 节点与 fencing（2 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| POST | `/api/v1/teacher/nodes/{node_id}/fence` | 200 | 通过 |
| POST | `/api/v1/teacher/nodes/{node_id}/unfence` | 200 | 通过 |

