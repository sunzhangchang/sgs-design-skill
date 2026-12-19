# sanguosha-general-designer

用于设计、评审、改写三国杀自制武将与宗族技能的独立 Agent Skill，覆盖规则优先级、基础术语、玩法评价、命名方法与零依赖本地预检检索器。

遵循开放 [Agent Skills](https://agentskills.io/) 规范，兼容 **OpenAI Codex**、**Google Antigravity** 与 **DeepSeek Harness (`dsh`)**。

- **零第三方依赖**：核心参考文档可直接按需阅读；可选的本地检索与检查工具（`scripts/preflight.py`）仅依赖 Python 3 标准库。
- **单技能根目录结构**：仓库根目录即完整 skill，支持 `npx skills` 远程安装、内置跨平台脚本安装或直接软链。

## 快速安装

### 方式一：使用 `npx skills` 远程安装（最省事）

无需手动 clone 仓库，安装后可同时被 Codex、Antigravity 与 DeepSeek Harness 发现：

```bash
# 全局安装到 Codex 与 Antigravity（~/.agents/skills 也会被 DeepSeek Harness 自动发现）
npx skills add sunzhangchang/sgs-design-skill -g -a codex -a antigravity

# 项目级安装（写入当前项目的 .agents/skills/，三端通用）
npx skills add sunzhangchang/sgs-design-skill -a codex -a antigravity
```

### 方式二：使用仓库内置安装脚本（零依赖，推荐本地维护/离线安装）

先克隆仓库，再运行 `scripts/install.py`（macOS/Linux 如无 `python` 命令请改用 `python3`）：

```bash
git clone https://github.com/sunzhangchang/sgs-design-skill.git sanguosha-general-designer
cd sanguosha-general-designer

# 1. 全局干净复制安装到 Codex、Antigravity、DeepSeek Harness（默认模式）
python scripts/install.py install --target all

# 2. 软链模式安装（改仓库立即生效；Windows 无管理员权限时自动回退为 NTFS 目录联接）
python scripts/install.py install --target all --mode link --force

# 3. 仅安装到单个平台
python scripts/install.py install --target codex
python scripts/install.py install --target antigravity
python scripts/install.py install --target deepseek

# 4. 安装到指定项目的共享目录（<project>/.agents/skills/sanguosha-general-designer，三端共用）
python scripts/install.py install --scope project --project /path/to/your/project

# 5. 查看安装状态 / 预览 / 卸载
python scripts/install.py status --target all
python scripts/install.py install --target all --dry-run
python scripts/install.py uninstall --target all
```

**复制模式（`--mode copy`，默认）** 只复制运行时必需文件（`SKILL.md`、`agents/`、`config/`、`references/`、`scripts/`），自动排除 `.git/`、`.codex/`、`.local/`、`tests/`、`__pycache__/` 与根 `README.md`，适合沙箱严格或不需要同步本地草稿的环境。

**常用可选参数**：

- `--target`: 支持 `all`、`agents`（别名 `shared`）、`codex`、`codex-home`（`$CODEX_HOME/skills` 或 `~/.codex/skills`）、`antigravity`（别名 `agy`）、`deepseek`（别名 `dsh` / `deepseek-harness`），可多次传入或逗号分隔。
- `--dest <dir>`: 安装到任意自定义 skills 父目录（结果位于 `<dir>/sanguosha-general-designer`）。
- `--force`: 覆盖已有安装（卸载或覆盖软链/目录联接时只移除链接本身，不会删除源仓库文件）。

### 方式三：各平台原生安装或配置引用

- **Codex 内置 `$skill-installer`**（因 `SKILL.md` 位于仓库根，需显式指定 `--path . --name sanguosha-general-designer`）：
  ```bash
  python3 install-skill-from-github.py --repo sunzhangchang/sgs-design-skill --path . --name sanguosha-general-designer
  ```
- **Antigravity `skills.json` 引用**（单层扫描，指向包含 `sanguosha-general-designer/` 的**父目录**）：
  ```json
  {
    "entries": [
      { "path": "/path/to/parent-dir" }
    ]
  }
  ```
- **DeepSeek Harness `customSkillDirs` 引用**（在 `$DSH_HOME/profiles/<name>/cordis.patch.yml` 中指向**父目录**）：
  ```yaml
  - id: skill-filesystem
    name: '@deepseek-ai/dsh-skill-filesystem'
    disabled: false
    config:
      customSkillDirs:
        - /path/to/parent-dir
  ```

## 三端路径与触发方式对照

| 平台 | 全局安装路径 | 项目级路径 | 调用方式 |
| --- | --- | --- | --- |
| **Codex** | `~/.agents/skills/sanguosha-general-designer/`（旧版也支持 `$CODEX_HOME/skills/`） | `<repo>/.agents/skills/sanguosha-general-designer/` | 隐式触发，或 `$sanguosha-general-designer` / `/skills` |
| **Antigravity** | `~/.gemini/config/skills/sanguosha-general-designer/`（CLI 也扫描 `~/.agents/skills/`） | `<repo>/.agents/skills/sanguosha-general-designer/` | 隐式触发，或显式提及技能名 |
| **DeepSeek Harness (`dsh`)** | `$DSH_HOME/skills/sanguosha-general-designer/`（默认 `~/.dsh/skills/`，优先级 400）或 `~/.agents/skills/sanguosha-general-designer/`（优先级 500） | `<repo>/.dsh/skills/` 或 `<repo>/.agents/skills/` | 隐式触发，或 `/sanguosha-general-designer` |

> **注意**：三个平台都会按单层目录扫描 `<skills-root>/<skill-name>/SKILL.md`。手动克隆或复制时，请确保目录名为 `sanguosha-general-designer`（与 `SKILL.md` 中的 `name` 一致）。

## 校验与开发测试

```bash
# 校验 SKILL.md frontmatter、相对链接、软链安全与 agents/openai.yaml
python scripts/preflight.py validate --strict

# 校验预检路由与知识索引
python scripts/preflight.py doctor --rebuild

# 运行单元测试
python -m unittest discover -s tests -v
```

本地预检索引缓存默认写入系统临时目录；若所在沙箱限制临时目录写入，可通过环境变量 `SGS_PREFLIGHT_CACHE_DIR` 指定自定义缓存目录。

## 仓库结构

```text
sanguosha-general-designer/
├── SKILL.md            # 技能入口（frontmatter + 工作流指令）[运行时]
├── agents/openai.yaml  # Codex 界面元数据（其余平台自动忽略）[运行时]
├── config/             # 预检路由与权威层级配置 [运行时]
├── references/         # 规则术语、设计评价、机制与命名参考库 [运行时]
├── scripts/            # 本地预检检索、文本检查、规范校验与安装脚本 [运行时]
├── tests/              # 单元测试 [仅开发]
└── README.md           # 安装与维护说明 [仅开发]
```
