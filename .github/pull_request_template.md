## 改了什么

<!-- 做了什么、为什么。关联的 Issue 写成 Fixes #编号。 -->

## 检查

- [ ] `uv run ruff check eeeyse tests`、`uv run lint-imports`、`uv run pytest -q` 都通过
- [ ] 改动了页面或命令时，README 或用户指南已同步
- [ ] 新增的数据库变化用新的迁移文件，没有改已有迁移
- [ ] 没有提交 API key、`data/`、个人的 `config.toml` 和本机路径
- [ ] `CHANGELOG.md` 的「未发布」一节已记录
