# 0000 工程依赖基线

## 背景

第 0 步需要可重复安装的 Python 和 TypeScript 环境，并为引擎与行情验证锁定候选版本。

## 决定

- Python 使用 3.12.13，uv 使用 0.11.17。Node 使用 24.21.0，pnpm 使用 10.17.0。将两端依赖锁文件提交到仓库，并在 CI 和容器构建中按锁文件安装。
- NautilusTrader 锁定为 1.231.0。该版本发布了适用于 Linux x86-64、ARM64 的 CPython 3.12 wheel。使用 Debian Bookworm 容器提供所需的 glibc。原型撮合规则验证与引擎选择记录在第 1 步的 ADR 0001。 [PyPI 版本](https://pypi.org/project/nautilus-trader/1.231.0/)
- 富途 SDK 锁定 `futu-api==10.9.6908`，与规格中的 OpenD 发行版本对应。真实账号的连接和历史请求需要用该版本组合验证。 [PyPI 版本](https://pypi.org/project/futu-api/10.9.6908/)
- Lightweight Charts 锁定为 5.3.0。TypeScript 保持规格要求的 5.x，锁定为 5.9.3。 [Lightweight Charts 发行版本](https://github.com/tradingview/lightweight-charts/releases/tag/v5.3.0)
