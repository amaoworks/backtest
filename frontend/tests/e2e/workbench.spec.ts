import { expect, type Page, test } from "@playwright/test";

async function submitAndFinish(page: Page) {
  const created = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname === "/api/jobs" &&
      response.status() === 202,
  );
  await page.getByRole("button", { name: "运行回测" }).click();
  const response = await created;
  const body = (await response.json()) as { id: string };
  await expect
    .poll(
      async () => {
        const job = await page.request.get(`/api/jobs/${body.id}`);
        return ((await job.json()) as { status: string }).status;
      },
      { timeout: 30_000 },
    )
    .toBe("succeeded");
  await expect(page.getByRole("status").first()).toContainText("完成");
}

test("setup, k-line main chart, review, playback, overlay, and export", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto("/");
  await page.getByRole("link", { name: "使用 YPASS 登录" }).click();
  await expect(page.getByRole("button", { name: "运行回测" })).toBeVisible();

  await page.screenshot({
    path: "test-results/01-launchpad.png",
    fullPage: true,
  });

  // Upload CSV in Market tab
  await page.getByLabel("数据源").selectOption("upload");
  const uploading = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname === "/api/uploads",
  );
  await page.getByLabel("上传 CSV").setInputFiles("public/sample-daily.csv");
  const upload = await uploading;
  expect(upload.status()).toBe(200);
  const { id: uploadId } = (await upload.json()) as { id: string };
  await expect(page.getByLabel("已上传文件")).toHaveValue(uploadId);
  await expect(page.getByRole("status").first()).toContainText("已上传行情");
  await page.getByLabel("开始").fill("2024-01-02");
  await page.getByLabel("结束").fill("2024-01-05");

  // Switch to Strategy tab in right inspector
  await page.getByRole("tab", { name: "策略" }).click();
  await page.getByLabel("策略", { exact: true }).selectOption("sma_cross");
  await expect(page.getByLabel("止损（%，0 关闭）")).toBeVisible();
  await expect(page.getByLabel("单次投入（可用现金 %）")).toBeVisible();

  // Switch back to Market tab to test period lock for intraday_t
  await page.getByRole("tab", { name: "行情" }).click();
  await page.getByLabel("周期").selectOption("1d");
  await page.getByRole("tab", { name: "策略" }).click();
  await page.getByLabel("策略", { exact: true }).selectOption("intraday_t");
  await expect(page.getByLabel("限价成交模型")).toBeVisible();
  await page.getByRole("tab", { name: "行情" }).click();
  await expect(page.getByLabel("周期")).toHaveValue("5m");
  await expect(page.getByLabel("周期")).toBeDisabled();

  await page.getByRole("tab", { name: "策略" }).click();
  await page.getByLabel("策略", { exact: true }).selectOption("buy_hold");

  // Capital tab shows fee & slippage directly
  await page.getByRole("tab", { name: "资金" }).click();
  await expect(page.getByLabel("费率")).toBeVisible();
  await expect(page.getByLabel("滑点")).toBeVisible();

  await submitAndFinish(page);
  await expect(page.getByTestId("net-pnl")).not.toHaveText("—");
  await expect(page.getByTestId("metrics-meta")).toContainText("总费用");

  // Main chart defaults to K-line + buy/sell markers
  const kline = page.getByTestId("kline-chart");
  await expect(kline).toBeVisible();
  await expect(kline).toHaveAttribute("data-bars", /[1-9]\d*/);
  await expect(kline).toHaveAttribute("data-fills", /[1-9]\d*/);

  await page.screenshot({
    path: "test-results/02-kline-workbench.png",
    fullPage: true,
  });

  // Switch to 逐日复盘与回放 tab in Strategy Tester
  await page.getByRole("tab", { name: "逐日复盘与回放" }).click();
  await page.getByLabel("交易日").selectOption("2024-01-02");
  const fill = page.locator("tbody tr", { hasText: "fill" }).first();
  await fill.click();
  await expect(page.getByTestId("review-chart")).toHaveAttribute(
    "data-selected-order",
    /.+/,
  );
  await expect(page.getByTestId("review-chart")).toHaveAttribute(
    "data-bar-dates",
    /2024-01-02,2024-01-03/,
  );
  await expect(page.getByTestId("fill-detail")).toContainText("成交");
  await expect(page.getByTestId("fill-detail")).toContainText("高低区间");

  // Deep link preserves run, day, and event across auth redirect
  await expect(page).toHaveURL(
    (url) =>
      url.searchParams.has("run") &&
      url.searchParams.get("day") === "2024-01-02" &&
      url.searchParams.has("event"),
  );
  const deepLink = new URL(page.url());
  await page.context().clearCookies({ name: "bt_session" });
  await page.goto(deepLink.href);
  const login = page.getByRole("link", { name: "使用 YPASS 登录" });
  await expect(login).toHaveAttribute(
    "href",
    `/api/auth/login?next=${encodeURIComponent(deepLink.pathname + deepLink.search)}`,
  );
  await login.click();
  await expect(page).toHaveURL(deepLink.href);
  await expect(page.getByLabel("交易日")).toHaveValue("2024-01-02");
  await expect(page.getByTestId("review-chart")).toHaveAttribute(
    "data-selected-order",
    deepLink.searchParams.get("event") ?? "",
  );

  // Playback scrubber updates visible bars
  const before = Number(
    await page.getByTestId("review-chart").getAttribute("data-visible-bars"),
  );
  await page.getByLabel("回放").fill("0");
  const after = Number(
    await page.getByTestId("review-chart").getAttribute("data-visible-bars"),
  );
  expect(after).toBeLessThan(before);
  expect(after).toBe(1);

  // Use template from History tab & overlay comparison
  await page.getByRole("tab", { name: /^历史与叠加/ }).click();
  await page.getByRole("button", { name: "以此为模板" }).first().click();
  await expect(page.getByRole("status").first()).toContainText("模板");

  await submitAndFinish(page);
  await page.getByRole("tab", { name: /^历史与叠加/ }).click();
  const enabled = page.locator("button:enabled", { hasText: /^叠加$/ });
  await expect(enabled).toHaveCount(1, { timeout: 15_000 });
  await enabled.click();
  // Clicking 叠加 automatically switches chart to 累计盈亏 overlay
  await expect(page.getByTestId("overview-chart")).toHaveAttribute(
    "data-overlay",
    "true",
  );
  await expect(page.getByTestId("compare-summary")).toContainText(
    "策略期末净盈亏相差",
  );

  // Overlay remains active across 相对基准 and 回撤 views
  await page.getByRole("button", { name: "相对基准" }).click();
  await expect(page.getByTestId("overview-chart")).toHaveAttribute(
    "data-overlay",
    "true",
  );
  await page.getByRole("button", { name: "回撤" }).click();
  await expect(page.getByTestId("overview-chart")).toHaveAttribute(
    "data-overlay",
    "true",
  );
  await page.getByRole("button", { name: "累计盈亏" }).click();

  await page.getByRole("tab", { name: "资金" }).click();
  await page.getByLabel("初始资金").fill("10000");
  await submitAndFinish(page);
  await page.getByRole("tab", { name: /^历史与叠加/ }).click();
  await expect(enabled).toHaveCount(0, { timeout: 15_000 });
  const incompatible = page.locator("button", { hasText: /^叠加$/ }).nth(1);
  await expect(incompatible).toBeDisabled();
  await expect(incompatible).toHaveAttribute(
    "title",
    "行情版本、区间或初始资金不一致，不能叠加。",
  );

  // Export JSON triggers download and verifies summary consistency
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "导出结果 JSON" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^backtest-.*-result\.json$/);
  await expect(page.getByText("页面指标与导出结果一致")).toBeVisible();
  await page.screenshot({
    path: process.env.WORKBENCH_SHOT ?? "test-results/workbench.png",
    fullPage: true,
  });
  expect(errors).toEqual([]);
});

test("symbol search, batch import, and saved strategies persist across reloads", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto("/");
  await page.getByRole("link", { name: "使用 YPASS 登录" }).click();
  await expect(page.getByRole("button", { name: "运行回测" })).toBeVisible();

  // Search by Chinese alias and import from dropdown
  const symbolInput = page.getByLabel("代码");
  await symbolInput.click();
  await symbolInput.fill("英伟达");
  const option = page.getByRole("option", { name: /US\.NVDA/ });
  await expect(option).toBeVisible();
  await option.getByRole("button", { name: "导入" }).click();
  await expect(page.getByLabel("已导入标的")).toContainText("NVDA");

  // Batch import multiple bare tickers
  await page.getByRole("button", { name: "+ 导入标的" }).click();
  await page.getByLabel("批量导入标的").fill("SPY, QQQ\nTSLA");
  await page.getByRole("button", { name: "确认导入" }).click();
  await expect(page.getByLabel("已导入标的")).toContainText("QQQ");
  await expect(page.getByLabel("已导入标的")).toContainText("TSLA");

  // Click a watchlist chip to select it
  await page
    .getByLabel("已导入标的")
    .getByRole("button", { name: "QQQ", exact: true })
    .click();
  await expect(symbolInput).toHaveValue("US.QQQ");

  // Configure and save a strategy preset in Strategy tab
  await page.getByRole("tab", { name: "策略" }).click();
  await page.getByLabel("策略", { exact: true }).selectOption("sma_cross");
  await page.getByLabel("短均线").fill("8");
  await page.getByLabel("长均线").fill("21");
  await page.getByLabel("止损（%，0 关闭）").fill("5");
  await page.getByRole("button", { name: "保存当前策略" }).click();
  await page.getByLabel("策略方案名称").fill("纳指双均线 8/21");
  await page.getByLabel("策略备注").fill("带 5% 止损");
  await page.getByRole("button", { name: "另存为新策略" }).click();
  await expect(page.getByLabel("已保存方案列表")).toContainText(
    "纳指双均线 8/21",
  );

  // Reload and apply saved strategy
  await page.reload();
  await page.getByRole("tab", { name: "策略" }).click();
  await expect(page.getByLabel("已保存方案列表")).toContainText(
    "纳指双均线 8/21",
  );
  await page.getByRole("button", { name: /^纳指双均线 8\/21/ }).click();
  await expect(page.getByLabel("策略", { exact: true })).toHaveValue(
    "sma_cross",
  );
  await expect(page.getByLabel("短均线")).toHaveValue("8");
  await expect(page.getByLabel("长均线")).toHaveValue("21");
  await expect(page.getByLabel("止损（%，0 关闭）")).toHaveValue("5");

  // Delete saved strategy
  await page.getByRole("button", { name: "删除方案 纳指双均线 8/21" }).click();
  await expect(page.getByLabel("已保存方案列表")).toHaveCount(0);

  // Admin can open Futu WebAPI settings modal, save overrides, and reset to env
  await page.getByRole("button", { name: "行情源" }).click();
  const dialog = page.getByRole("dialog", { name: "行情源" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("tab", { name: "富途" }).click();
  await expect(dialog).toContainText("来源：环境变量");
  await dialog.getByLabel("富途 30 秒限频").fill("30");
  await dialog.getByLabel("富途 K 线时间语义").selectOption("bar_end");
  await dialog.getByRole("button", { name: "保存配置" }).click();
  await expect(dialog).toContainText("来源：网页后台");
  await dialog.getByRole("button", { name: "恢复环境变量默认" }).click();
  await expect(dialog).toContainText("来源：环境变量");
  await dialog.getByRole("button", { name: "关闭", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("strategy plaza shares, imports, publishes, loads and unshares presets", async ({
  page,
}) => {
  test.setTimeout(90_000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  const presetName = "广场双均线方案";
  const directName = "广场直接发布方案";
  const nav = page.getByRole("navigation", { name: "主工作区切换" });
  const plazaNav = nav.getByRole("button", { name: /^策略广场/ });
  const chartNav = nav.getByRole("button", { name: "图表工作台" });
  const presetList = page.getByLabel("已保存方案列表");
  const presetCard = presetList
    .locator(".preset-card")
    .filter({ hasText: presetName });
  const sharedCard = page
    .getByTestId("plaza-card")
    .filter({ hasText: presetName });
  const directCard = page
    .getByTestId("plaza-card")
    .filter({ hasText: directName });

  await page.goto("/");
  await page.getByRole("link", { name: "使用 YPASS 登录" }).click();
  await expect(page.getByRole("button", { name: "运行回测" })).toBeVisible();
  await page.getByLabel("周期").selectOption("1d");
  await page.getByRole("tab", { name: "策略" }).click();
  await page.getByLabel("策略", { exact: true }).selectOption("sma_cross");
  await page.getByLabel("短均线").fill("8");
  await page.getByLabel("长均线").fill("21");
  await page.getByRole("button", { name: "保存当前策略" }).click();
  await page.getByLabel("策略方案名称").fill(presetName);
  await page.getByLabel("策略备注").fill("用于测试搜索的趋势方案");
  await page.getByRole("button", { name: "另存为新策略" }).click();
  await presetCard
    .getByRole("button", { name: `分享方案 ${presetName}` })
    .click();
  await expect(presetCard.getByText("已分享", { exact: true })).toBeVisible();

  await page.getByLabel("短均线").fill("9");
  await page.getByRole("button", { name: "保存当前策略" }).click();
  await page.getByRole("button", { name: `覆盖「${presetName}」` }).click();
  await expect(presetCard).toContainText("MA 9/21");
  await presetCard
    .getByRole("button", { name: `同步分享方案 ${presetName}` })
    .click();
  await expect(page.getByRole("status")).toContainText(
    `已同步「${presetName}」`,
  );

  await plazaNav.click();
  await expect(page.getByRole("heading", { name: "策略广场" })).toBeVisible();
  await expect(plazaNav.locator(".nav-count")).toHaveText("1");
  await expect(sharedCard).toContainText("alice · 已被添加 0 次");
  await expect(sharedCard).toContainText("MA 9/21");
  await sharedCard.getByText("查看参数明细", { exact: true }).click();
  await expect(
    sharedCard.getByText("短均线：9", { exact: true }),
  ).toBeVisible();
  const search = page.getByLabel("搜索策略广场");
  await search.fill("找不到的方案");
  await expect(page.getByText("没有匹配的策略")).toBeVisible();
  await search.fill("趋势方案");
  await expect(sharedCard).toBeVisible();
  await page.getByLabel("策略类型筛选").selectOption("buy_hold");
  await expect(sharedCard).toHaveCount(0);
  await page.getByLabel("策略类型筛选").selectOption("sma_cross");
  await page.getByLabel("周期筛选").selectOption("1d");
  await page
    .getByRole("group", { name: "分享范围" })
    .getByRole("button", { name: "我分享的" })
    .click();
  await page
    .getByRole("group", { name: "排序方式" })
    .getByRole("button", { name: "最多添加" })
    .click();
  await expect(sharedCard).toBeVisible();
  await page.getByLabel("周期筛选").selectOption("5m");
  await expect(page.getByText("没有匹配的策略")).toBeVisible();
  await page.getByRole("button", { name: "清除筛选" }).click();

  await chartNav.click();
  await presetCard
    .getByRole("button", { name: `删除方案 ${presetName}` })
    .click();
  await expect(presetCard).toHaveCount(0);
  await plazaNav.click();
  await sharedCard
    .getByRole("button", { name: `添加策略 ${presetName}` })
    .click();
  await expect(sharedCard).toContainText("已被添加 1 次");
  await expect(
    sharedCard.getByRole("button", { name: `添加策略 ${presetName}` }),
  ).toBeDisabled();
  await expect(
    sharedCard.getByText("已在我的策略", { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("status")).toContainText(
    `已添加「${presetName}」到已保存策略`,
  );

  await chartNav.click();
  await expect(presetCard).toBeVisible();
  await expect(page.getByLabel("短均线")).toHaveValue("9");
  await page.getByRole("tab", { name: "行情" }).click();
  await page.getByLabel("数据源").selectOption("upload");
  await page.getByRole("tab", { name: "策略" }).click();
  await page.getByLabel("策略", { exact: true }).selectOption("buy_hold");
  await plazaNav.click();
  await page.getByRole("button", { name: "分享当前策略" }).click();
  const publish = page.getByTestId("plaza-publish-box");
  await expect(publish.getByLabel("策略名称")).not.toHaveValue("");
  await publish.getByLabel("策略名称").fill(directName);
  await publish.getByLabel("策略说明（可选）").fill("直接分享买入持有");
  await publish.getByRole("button", { name: "发布到策略广场" }).click();
  await expect(page.getByRole("status")).toContainText(
    `已发布「${directName}」`,
  );
  await expect(directCard).toContainText("直接分享买入持有");
  await directCard
    .getByRole("button", { name: `载入策略 ${directName}` })
    .click();
  await expect(page.getByLabel("策略", { exact: true })).toHaveValue(
    "buy_hold",
  );
  await expect(page.getByRole("status").first()).toContainText(
    `已从策略广场载入「${directName}」`,
  );

  await page.getByRole("tab", { name: "行情" }).click();
  await expect(page.getByLabel("数据源")).toHaveValue("upload");
  await page.getByLabel("上传 CSV").setInputFiles("public/sample-daily.csv");
  await expect(page.getByRole("status").first()).toContainText("已上传行情");
  await page.getByLabel("开始").fill("2024-01-02");
  await page.getByLabel("结束").fill("2024-01-05");
  await submitAndFinish(page);

  await plazaNav.click();
  await directCard
    .getByRole("button", { name: `取消分享 ${directName}` })
    .click();
  await expect(directCard).toHaveCount(0);
  await sharedCard
    .getByRole("button", { name: `取消分享 ${presetName}` })
    .click();
  await expect(sharedCard).toHaveCount(0);
  await chartNav.click();
  await page.getByRole("tab", { name: "策略" }).click();
  await expect(presetCard).toBeVisible();
  expect(errors).toEqual([]);
});

test("strategy studio, new strategies, and rule builder run & reload as presets", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("link", { name: "使用 YPASS 登录" }).click();

  await page.getByLabel("数据源").selectOption("upload");
  const uploading = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname === "/api/uploads",
  );
  await page.getByLabel("上传 CSV").setInputFiles("public/sample-daily.csv");
  expect((await uploading).ok()).toBe(true);
  await expect(page.getByRole("status").first()).toContainText("已上传行情");
  await page.getByLabel("开始").fill("2024-01-02");
  await page.getByLabel("结束").fill("2024-01-05");

  // Open full-width Strategy Studio
  await page.getByRole("button", { name: /^策略工坊/ }).click();
  const catalog = page.getByRole("listbox", { name: "内置策略目录" });
  for (const [name, label] of [
    [/RSI 超卖超买/, "RSI 周期"],
    [/布林带回归/, "布林带周期"],
    [/唐奇安通道突破/, "通道周期"],
    [/固定金额定投/, "投入间隔（K 线）"],
  ] as const) {
    await catalog.getByRole("option", { name }).click();
    await expect(page.getByLabel(label, { exact: true })).toBeVisible();
  }

  // Select Rule Builder in Strategy Studio
  await catalog.getByRole("option", { name: /规则构建器/ }).click();
  const builder = page.getByRole("group", { name: "规则构建器", exact: true });
  for (const template of [
    "MACD 金叉",
    "布林带突破",
    "RSI 超卖反弹",
    "双均线",
  ]) {
    await builder.getByRole("button", { name: template, exact: true }).click();
    await expect(builder.locator(".field-error")).toHaveCount(0);
  }

  await page.screenshot({
    path: "test-results/03-strategy-studio-rules.png",
    fullPage: true,
  });

  await builder.getByRole("button", { name: "添加指标", exact: true }).click();
  await builder.getByLabel("指标 3 名称").fill("fast");
  await expect(builder.getByText("指标：指标名称不能重复。")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "运行回测并查看图表" }),
  ).toBeDisabled();
  await builder.getByLabel("指标 3 名称").fill("close_px");
  await builder
    .getByRole("button", { name: "删除指标 2", exact: true })
    .click();
  await expect(builder.getByText("找不到指标 slow。")).toBeVisible();
  await builder
    .getByRole("button", { name: "删除指标 1", exact: true })
    .click();

  await builder
    .getByLabel("买入条件第 1 项左侧", { exact: true })
    .selectOption("ref:close_px");
  await builder.getByLabel("买入条件第 1 项运算符").selectOption(">");
  await builder
    .getByLabel("买入条件第 1 项右侧", { exact: true })
    .selectOption("number");
  await builder.getByLabel("买入条件第 1 项右侧数值").fill("100");
  await builder
    .getByRole("button", { name: "买入条件添加条件组", exact: true })
    .click();
  await builder.getByLabel("买入条件第 2 项子组组合方式").selectOption("or");
  await builder
    .getByLabel("卖出条件第 1 项左侧", { exact: true })
    .selectOption("ref:close_px");
  await builder.getByLabel("卖出条件第 1 项运算符").selectOption(">=");
  await builder
    .getByLabel("卖出条件第 1 项右侧", { exact: true })
    .selectOption("number");
  await builder.getByLabel("卖出条件第 1 项右侧数值").fill("102");
  await builder.getByLabel("仓位方式").selectOption("shares");
  await builder.getByLabel("固定买入股数").fill("3");
  await builder.getByLabel("追踪止损（%）").fill("5");
  await expect(builder.locator(".field-error")).toHaveCount(0);

  // Save preset in Strategy Studio
  await page.getByRole("button", { name: "保存当前策略" }).click();
  await page.getByLabel("策略方案名称").fill("收盘阈值规则");
  await page.getByRole("button", { name: "另存为新策略" }).click();
  const saved = page.getByRole("button", { name: /^收盘阈值规则/ });
  await expect(saved).toBeVisible();

  // Run directly from Strategy Studio -> transitions to Chart Workbench with K-line & trades
  const created = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname === "/api/jobs" &&
      response.status() === 202,
  );
  await page.getByRole("button", { name: "运行回测并查看图表" }).click();
  const body = (await (await created).json()) as { id: string };
  await expect
    .poll(
      async () => {
        const job = await page.request.get(`/api/jobs/${body.id}`);
        return ((await job.json()) as { status: string }).status;
      },
      { timeout: 30_000 },
    )
    .toBe("succeeded");

  await expect(page.getByTestId("metrics-meta")).toContainText("总费用");
  await expect(page.getByTestId("kline-chart")).toBeVisible();
  await expect(page.getByLabel("全部成交明细")).toContainText("2024-01-03");

  // Reload and re-apply saved preset from Strategy Studio
  await page.reload();
  await page.getByRole("button", { name: /^策略工坊/ }).click();
  await saved.click();
  await expect(builder.getByLabel("指标 1 名称")).toHaveValue("close_px");
  await expect(builder.getByLabel("买入条件第 2 项子组组合方式")).toHaveValue(
    "or",
  );
  await expect(builder.getByLabel("买入条件第 1 项右侧数值")).toHaveValue(
    "100",
  );
  await expect(builder.getByLabel("固定买入股数")).toHaveValue("3");
  await expect(builder.getByLabel("追踪止损（%）")).toHaveValue("5");
  await page.getByRole("button", { name: "删除方案 收盘阈值规则" }).click();
  await expect(saved).toHaveCount(0);
});

test("composite editor runs short sleeves and switches trade and review attribution", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("link", { name: "使用 YPASS 登录" }).click();
  await page.getByLabel("数据源").selectOption("upload");
  const uploading = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname === "/api/uploads",
  );
  await page.getByLabel("上传 CSV").setInputFiles("public/sample-daily.csv");
  expect((await uploading).ok()).toBe(true);
  await expect(page.getByRole("status").first()).toContainText("已上传行情");
  await page.getByLabel("开始").fill("2024-01-02");
  await page.getByLabel("结束").fill("2024-01-05");

  await page.getByRole("button", { name: /^策略工坊/ }).click();
  await page
    .getByRole("listbox", { name: "内置策略目录" })
    .getByRole("option", { name: /复合策略/ })
    .click();
  await expect(page.getByText("多腿组合 · 支持做空")).toBeVisible();
  const editor = page.getByRole("group", { name: "复合策略编辑器" });
  await editor.getByRole("button", { name: "做空底仓 + 逢高加空反 T" }).click();
  await expect(
    editor
      .getByRole("group", { name: "逢高加空反 T", exact: true })
      .getByLabel("多空方向"),
  ).toHaveValue("short");
  await editor
    .getByRole("button", { name: "做空底仓 + 上涨顺势做 T（减空）" })
    .click();
  const tLeg = editor.getByRole("group", { name: "上涨端做多 T", exact: true });
  await tLeg.getByLabel("入场偏移（bps）").fill("80");
  await tLeg.getByLabel("尾盘平仓（仅 5 分钟）").check();
  const run = page.getByRole("button", { name: "运行回测并查看图表" });
  await expect(editor.getByRole("alert")).toContainText(
    "日线做 T 无法开启尾盘平仓",
  );
  await expect(run).toBeDisabled();
  await tLeg.getByLabel("尾盘平仓（仅 5 分钟）").uncheck();

  await editor.getByRole("button", { name: "添加策略腿" }).click();
  const extra = editor.getByRole("group", { name: "增强腿 1", exact: true });
  await extra.getByLabel("腿 ID").fill("base_short");
  await expect(editor.getByRole("alert")).toContainText("腿 ID 不能重复");
  await extra.getByLabel("腿 ID").fill("opening_hedge");
  await extra.getByLabel("固定股数", { exact: true }).fill("20");
  await extra.getByLabel("腿名称").fill("开盘对冲腿");
  await expect(editor.getByRole("alert")).toHaveCount(0);
  await page.screenshot({
    path: "test-results/04-composite-editor.png",
    fullPage: true,
  });

  await run.click();
  await expect(page.getByTestId("open-position")).toHaveText("空头 80 股", {
    timeout: 30_000,
  });
  await expect(page.getByTestId("chart-position")).toHaveText("空头 80 股");
  const attribution = page.getByRole("table", { name: "分腿收益归因" });
  await expect(
    attribution.getByRole("row", { name: /做空底仓/ }),
  ).toContainText("空头 100 股");
  await expect(
    attribution.getByRole("row", { name: /开盘对冲腿/ }),
  ).toContainText("多头 20 股");

  const list = page.getByLabel("全部成交明细");
  await expect(
    page.getByRole("button", { name: "组合实际成交" }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(list).not.toContainText("开盘对冲腿");
  await page.getByRole("button", { name: "分腿成交明细" }).click();
  await page.getByLabel("按策略腿筛选成交").selectOption("opening_hedge");
  await expect(list.locator("tbody tr")).toHaveCount(1);
  await expect(list.locator("tbody tr")).toContainText("开盘对冲腿");
  await list.locator("tbody tr").click();

  await page.getByRole("tab", { name: "逐日复盘与回放" }).click();
  await expect(page.getByRole("button", { name: "分腿事件" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByTestId("fill-detail")).toContainText("开盘对冲腿");
  await expect(page.getByTestId("fill-detail")).toContainText("空头 80 股");
  await page.getByRole("button", { name: "组合事件" }).click();
  await expect(page.getByLabel("订单事件表")).not.toContainText("开盘对冲腿");
});
