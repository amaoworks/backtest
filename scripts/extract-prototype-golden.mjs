import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const prototype = readFileSync(
  new URL("../docs/prototype/backtest-workbench.html", import.meta.url),
  "utf8",
);
const fixtures = new URL(
  "../backend/tests/fixtures/prototype/",
  import.meta.url,
);
const calculationStart = prototype.indexOf(
  "'use strict'",
  prototype.indexOf("<script>"),
);
const calculationEnd = prototype.indexOf("const palette", calculationStart);
const parserStart = prototype.indexOf("function parseResult(");
const parserEnd = prototype.indexOf("function downloadJson(", parserStart);

if (
  [calculationStart, calculationEnd, parserStart, parserEnd].some(
    (index) => index < 0,
  )
) {
  throw new Error("找不到原型的计算区或结果解析函数");
}

const functions = runInNewContext(
  [
    prototype.slice(calculationStart, calculationEnd),
    prototype.slice(parserStart, parserEnd),
    "const eventNames = {submit: '委托', fill: '成交', cancel: '撤单'};",
    "const sideNames = {BUY: '买入', SELL: '卖出'};",
    "({ datasets, builtIns, runBacktest, summarize, parseResult });",
  ].join("\n"),
  {},
  { timeout: 2000 },
);

const mode = process.argv[2];
if (mode === "--parse") {
  functions.parseResult(readFileSync(0, "utf8"));
} else {
  const check = mode === "--check";
  if (mode && !check)
    throw new Error("用法: extract-prototype-golden.mjs [--check|--parse]");
  const { datasets, builtIns, runBacktest, summarize } = functions;
  const defaultSma = { fast: 10, slow: 30 };
  const defaultT = {
    baseShares: 100,
    orderShares: 100,
    maxShares: 200,
    entryCents: 6,
    targetCents: 13,
    costCents: 0,
    fillRule: "through",
  };
  const cases = [
    ["G01", "daily", "hold"],
    ["G02", "daily", "sma"],
    ["G03", "daily", "sma", { stopLoss: 3, takeProfit: 6 }],
    ["G04", "daily", "sma", { allocation: 50, params: { fast: 5, slow: 20 } }],
    ["G05", "daily", "sma", { start: datasets.daily.days[59].date }],
    ["G06", "daily", "sma", { feeBps: 0, slipBps: 0 }],
    ["G07", "daily", "sma", { capital: 50 }],
    ["G08", "intraday", "intraday"],
    ["G09", "intraday", "intraday", { params: { fillRule: "touch" } }],
    ["G10", "intraday", "intraday", { params: { costCents: 1 } }],
    ["G11", "intraday", "intraday", { params: { baseShares: 0 } }],
    ["G12", "intraday", "intraday", { params: { maxShares: 100 } }],
    ["G13", "intraday", "intraday", { capital: 10250 }],
    ["G14", "intraday", "sma"],
    ["G15", "intraday", "hold"],
    ["G16", "intraday", "intraday", { capital: 9500 }],
  ];

  if (!check) mkdirSync(new URL("expected/", fixtures), { recursive: true });
  function output(name, text) {
    const file = new URL(name, fixtures);
    if (check) {
      if (readFileSync(file, "utf8") !== text) {
        throw new Error("原型样本已变更，请重新生成 " + name);
      }
    } else {
      writeFileSync(file, text);
    }
  }

  for (const [name, dataset] of Object.entries(datasets)) {
    const rows = dataset.days.flatMap(({ date, bars }) =>
      bars.map(({ time, open, high, low, close, volume }) =>
        [date, time, open, high, low, close, volume ?? ""].join(","),
      ),
    );
    output(
      name + ".csv",
      ["date,time,open,high,low,close,volume", ...rows, ""].join("\n"),
    );
  }

  for (const [id, dataKey, strategyKind, changes = {}] of cases) {
    const dataset = datasets[dataKey];
    const builtIn = builtIns[strategyKind];
    const initialParams =
      strategyKind === "sma"
        ? defaultSma
        : strategyKind === "intraday"
          ? defaultT
          : {};
    const config = {
      strategy: strategyKind,
      strategyKind,
      name: builtIn.name,
      dataKey,
      start: dataset.days[0].date,
      end: dataset.days.at(-1).date,
      capital: 25000,
      allocation: 100,
      feeBps: 1,
      slipBps: 2,
      stopLoss: 0,
      takeProfit: 0,
      ...changes,
      params: { ...initialParams, ...changes.params },
    };
    const definition = builtIn.build?.(config.params);
    const file = "expected/" + id + ".json";
    let result;
    try {
      result = runBacktest(dataset, config, definition);
    } catch (error) {
      if (id !== "G16" || error.message !== "初始资金不足以买入设定的底仓。")
        throw error;
      output(
        file,
        JSON.stringify({ config, error: "INSUFFICIENT_CAPITAL" }, null, 2) +
          "\n",
      );
      continue;
    }
    if (id === "G16") throw new Error("G16 应因初始资金不足失败");
    const { ddA, ddB, pctA, pctB, closed, wins, maxPosition } =
      summarize(result);
    const summary = { ddA, ddB, pctA, pctB, closed, wins, maxPosition };
    const days = result.days.map(({ date, bars, events }) => ({
      date,
      bars: bars.map(({ position, pnlA, pnlB }) => [position, pnlA, pnlB]),
      events: events.map(({ reason: _reason, ...event }) => event),
    }));
    const header = JSON.stringify({ config, summary }, null, 2).slice(0, -2);
    const rows = days.map((day) => "    " + JSON.stringify(day));
    output(file, header + ',\n  "days": [\n' + rows.join(",\n") + "\n  ]\n}\n");
  }
  console.log(
    (check ? "已核对" : "已生成") +
      "两份行情和 " +
      cases.length +
      " 个原型用例",
  );
}
