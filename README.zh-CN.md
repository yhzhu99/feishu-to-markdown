# Feishu to Markdown

[English](README.md)

将飞书文档、个人文档库、云盘和知识库迁移为一套完全离线、适合 Agent 阅读的归档。

## 为什么做这个项目

Word 导出更偏向视觉排版，但并不适合 Agent 检索、理解和修改，而且飞书导出的 DOCX 经常没有真正嵌入页面附件。Markdown 更适合作为 Agent 的阅读层，但仅仅把正文变成 Markdown 仍然不够：飞书图片可能是会过期的 `authcode` 地址，附件可能丢失真实文件名，知识库可能被扁平化，电子表格和多维表格也不应该粗暴转成 Markdown。

本项目的目标是生成一个可迁移到 Git、Obsidian、静态站点、其他知识库或任意 AI/Agent 工作流的自包含目录：

- Doc/Docx 正文转成 Markdown。
- 图片、画板和附件下载到页面旁的 `assets/`，使用相对链接。
- 恢复飞书能够提供的附件原始文件名。
- 严格保留知识库和个人文档库的父子层级。
- XLSX、BASE、PDF、CSV、PPTX、ZIP 等保留原格式。
- 不依赖飞书登录、临时下载地址或远程素材。
- 权限受限的内容明确报错，不把 `.url` 冒充为成功导出。
- 导出结束后再次实时盘点并复核文档 revision，避免只拿导出前的旧快照证明完整。

## 环境要求

- Python 3.10+
- Node.js
- 飞书官方 [飞书 CLI](https://www.feishu.cn/feishu-cli)
- 当前账号具备相应文档、云盘、知识库和搜索权限

安装官方 CLI 并按网页提示自行授权：

```bash
npx @larksuite/cli@latest install
```

不要把密码、验证码、Cookie 或 token 发给 Agent。

## 快速使用

```bash
git clone https://github.com/yhzhu99/feishu-to-markdown.git
cd feishu-to-markdown
python3 -m pip install -e .
```

推荐先只读盘点，再导出：

```bash
feishu-to-markdown inventory --output ~/Desktop/飞书离线归档 --domain 你的租户.feishu.cn
feishu-to-markdown export --output ~/Desktop/飞书离线归档 --domain 你的租户.feishu.cn
```

也可以执行可续跑的完整流程：

```bash
feishu-to-markdown all --output ~/Desktop/飞书离线归档 --domain 你的租户.feishu.cn
```

不安装 Python 包也可以直接运行 Skill 内脚本：

```bash
python3 skills/feishu-to-markdown/scripts/export.py all \
  --output ~/Desktop/飞书离线归档 \
  --domain 你的租户.feishu.cn
```

在 Windows 上如果没有 `python3`，可将命令替换为 `py -3`。

工具默认拒绝写入已有导出内容的目录。只有确认该目录由本工具创建后，才使用 `--resume` 续跑；续跑前会先核对现有 SHA-256 基线，并保留已经完成的文件。

权限受限或暂不支持的类型会让命令保持失败状态。若确认某项确实无法获取，可用 `--accept-exception '资源identity=接受原因'` 显式记录人工决定。此时报告使用 `complete_with_accepted_exceptions`，不会把缺失内容伪装成 `offline_ready`。

## 输出结构

```text
飞书离线归档/
├── Knowledge Bases/知识库名/原始/父子/路径/页面.md
├── Personal Library/原始/路径/页面.md
├── Drive/原始/路径/数据.xlsx
├── Shared Standalone/所有者/共享页面.md
├── manifest.json
├── manifest.csv
├── exceptions.json
├── final-inventory.json
├── live-check.json
├── verification-report.json
└── SHA256SUMS.txt
```

文档内素材统一放在同目录的 `assets/`：

```text
页面.md
assets/
├── 图片.png
├── 附件论文.pdf
└── 数据.xlsx
```

## 完成标准

工具会检查：

- 所有清单条目都有本地文件。
- 所有 Markdown 相对链接可解析且不会跳出归档目录。
- 不存在远程图片、音视频、嵌入对象或飞书临时 `authcode` 地址。
- 常见图片、PDF、Office/ZIP 容器没有明显损坏。
- 权限受限和导出失败的内容全部出现在 `exceptions.json`。
- 归档内每个文件都有 SHA-256 校验值。

只有 `verification-report.json` 中 `offline_ready` 为 `true`，才应该把它视为可以和飞书账号解绑的完整离线归档。

## 已知边界

- 飞书权限是最终边界。能看到标题不代表能够读取或导出内容。
- `bitable_no_table_permission` 需要源所有者开放表数据权限或提供导出文件；`.url` 不能算离线备份。
- Markdown 无法保存评论、历史版本、权限配置、审计日志以及所有飞书专有交互组件。
- 独立共享内容有时无法恢复原目录，只能归档到 `Shared Standalone/所有者/`。
- 当前命令基于飞书官方 CLI 1.0.73 实测接口；若新版本改变返回结构，请携带脱敏后的 `exceptions.json` 提交 Issue。

## Codex Skill

Skill 位于 [`skills/feishu-to-markdown`](skills/feishu-to-markdown)，名称为 `$feishu-to-markdown`。其中写明了完整迁移契约、格式选择、目录规则、附件恢复、限流续跑、权限例外和离线验收要求。

本项目采用 Apache-2.0 许可证。
