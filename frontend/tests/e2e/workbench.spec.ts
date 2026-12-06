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

test("setup, review, playback, overlay, and export", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto("/");
  await page.getByRole("link", { name: "使用 YPASS 登录" }).click();
  await expect(page.getByRole("button", { name: "运行回测" })).toBeVisible();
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
  await page.getByLabel("策略").selectOption("sma_cross");
  await expect(page.getByLabel("止损（%，0 关闭）")).toBeVisible();
  await expect(page.getByLabel("单次投入（可用现金 %）")).toBeVisible();
  await page.getByLabel("周期").selectOption("1d");
  await page.getByLabel("策略").selectOption("intraday_t");
  await expect(page.getByLabel("限价成交模型")).toBeVisible();
  await expect(page.getByLabel("周期")).toHaveValue("5m");
  await expect(page.getByLabel("周期")).toBeDisabled();
  await page.getByLabel("策略").selectOption("buy_hold");
  await page.getByText("费用与滑点").click();
  await expect(page.getByLabel("费率")).toBeVisible();
  await expect(page.getByLabel("滑点")).toBeVisible();
  await page.getByLabel("开始").fill("2024-01-02");
  await page.getByLabel("结束").fill("2024-01-05");
  await submitAndFinish(page);
  await expect(page.getByTestId("net-pnl")).not.toHaveText("—");
  await expect(page.getByTestId("metrics-meta")).toContainText("总费用");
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
  await page.getByRole("button", { name: "以此为模板" }).first().click();
  await expect(page.getByRole("status").first()).toContainText("模板");

  const before = Number(
    await page.getByTestId("review-chart").getAttribute("data-visible-bars"),
  );
  await page.getByLabel("回放").fill("0");
  const after = Number(
    await page.getByTestId("review-chart").getAttribute("data-visible-bars"),
  );
  expect(after).toBeLessThan(before);
  expect(after).toBe(1);
  await submitAndFinish(page);
  const enabled = page.locator("button:enabled", { hasText: /^叠加$/ });
  await expect(enabled).toHaveCount(1, { timeout: 15_000 });
  await enabled.click();
  await expect(page.getByTestId("overview-chart")).toHaveAttribute(
    "data-overlay",
    "true",
  );
  await expect(page.getByTestId("compare-summary")).toContainText(
    "策略期末净盈亏相差",
  );
  // Overlay remains active across 相对基准 and 回撤 views when benchmark matches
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
  await page.getByLabel("初始资金").fill("10000");
  await submitAndFinish(page);
  await expect(enabled).toHaveCount(0, { timeout: 15_000 });
  const incompatible = page.locator("button", { hasText: /^叠加$/ }).nth(1);
  await expect(incompatible).toBeDisabled();
  await expect(incompatible).toHaveAttribute(
    "title",
    "行情版本、区间或初始资金不一致，不能叠加。",
  );
  // Export JSON triggers an actual download AND verifies summary match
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

  // Configure and save a strategy preset
  await page.getByLabel("策略").selectOption("sma_cross");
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
  await expect(page.getByLabel("已保存方案列表")).toContainText(
    "纳指双均线 8/21",
  );
  await page.getByRole("button", { name: /^纳指双均线 8\/21/ }).click();
  await expect(page.getByLabel("策略")).toHaveValue("sma_cross");
  await expect(page.getByLabel("短均线")).toHaveValue("8");
  await expect(page.getByLabel("长均线")).toHaveValue("21");
  await expect(page.getByLabel("止损（%，0 关闭）")).toHaveValue("5");

  await page.screenshot({
    path: "test-results/workbench-features.png",
    fullPage: true,
  });

  // Delete saved strategy
  await page.getByRole("button", { name: "删除方案 纳指双均线 8/21" }).click();
  await expect(page.getByLabel("已保存方案列表")).toHaveCount(0);

  // Admin can open Futu WebAPI settings modal, save overrides, and reset to env
  await page.getByRole("button", { name: "富途配置" }).click();
  const dialog = page.getByRole("dialog", { name: "富途 WebAPI 配置" });
  await expect(dialog).toBeVisible();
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
