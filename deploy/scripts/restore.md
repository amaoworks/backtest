# 恢复演练

1. 停止 `api` 和 `worker`：`docker compose -f deploy/compose.yaml stop api worker`
2. 用备份覆盖数据目录：
   - `sqlite3` 备份文件复制为 `/data/app.db`
   - `results/`、`snapshots/`、`uploads/` 从当日备份目录复制回去
   - 清空目标数据目录中的 `cache/`。富途任务会重新拉取缺少的行情文件。
3. 启动：`docker compose -f deploy/compose.yaml start api worker`
4. 打开 3 个历史结果，并对其中 1 个执行复跑
5. 使用备份前已缓存的富途区间提交新任务，确认取数成功
6. 再次重启 `api` 和 `worker`，确认同一份历史仍然可见
