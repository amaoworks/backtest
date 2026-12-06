import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useLocation, useSearchParams } from "react-router";
import { ApiError, api } from "../../api/client";
import { getHealth } from "../../api/health";
import { overlayCompatibility } from "../../lib/compare";
import {
  lockedPeriod,
  mapBackendField,
  setupFromJobConfig,
  strategyParams,
  validateSetup,
  type SetupInput,
} from "../../lib/form";
import { signedMoney, tone } from "../../lib/time";
import { OverviewChart } from "./charts";
import { FutuAdminModal } from "./FutuAdminModal";
import { HistoryPanel } from "./HistoryPanel";
import { MetricsBar } from "./MetricsBar";
import { ReviewPanel } from "./ReviewPanel";
import { SetupPanel, type UploadMeta } from "./SetupPanel";
import type {
  CompareResponse,
  DayPayload,
  JobView,
  OverviewDay,
  SavedStrategyItem,
  StrategySchema,
  SummaryDocument,
  UploadItem,
  WatchlistImportResponse,
  WatchlistItem,
} from "./types";

const initialSetup: SetupInput = {
  label: "",
  source: "futu",
  symbol: "US.SPY",
  period: "5m",
  adjustment: "qfq",
  uploadId: "",
  start: "2024-01-02",
  end: "2024-01-05",
  capital: 25000,
  feeBps: 1,
  slippageBps: 2,
  strategyId: "buy_hold",
  fast: 10,
  slow: 30,
  allocationPct: 100,
  stopLossPct: 0,
  takeProfitPct: 0,
  baseShares: 100,
  orderShares: 100,
  maxShares: 200,
  entryCents: 6,
  targetCents: 13,
  costCents: 0,
  fillRule: "through",
};

export function Workbench() {
  const queryClient = useQueryClient();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialRun = searchParams.get("run");
  const initialDay = searchParams.get("day");
  const initialEvent = searchParams.get("event");

  const [form, setForm] = useState<SetupInput>(initialSetup);
  const [activePresetId, setActivePresetId] = useState<string | null>(null);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(initialRun);
  const [clearedSelection, setClearedSelection] = useState(false);
  const [message, setMessage] = useState("");
  const [fieldError, setFieldError] = useState<{
    field: string;
    message: string;
  } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [mode, setMode] = useState<"pnl" | "delta" | "draw">("pnl");
  const [day, setDay] = useState<string | null>(initialDay);
  const [selected, setSelected] = useState<number | null>(
    initialEvent && /^\d+$/.test(initialEvent) ? Number(initialEvent) : null,
  );
  const [referenceId, setReferenceId] = useState<string | null>(null);
  const [futuModalOpen, setFutuModalOpen] = useState(false);

  const me = useQuery({
    queryKey: ["me"],
    queryFn: () =>
      api<{
        id: string;
        username: string | null;
        display_name: string | null;
        role: string;
      }>("/api/me"),
    retry: false,
  });

  const health = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => getHealth(signal),
    refetchInterval: 60_000,
    retry: false,
  });

  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<StrategySchema[]>("/api/strategies"),
    enabled: me.isSuccess,
    staleTime: Infinity,
  });

  const savedStrategies = useQuery({
    queryKey: ["saved-strategies"],
    queryFn: () => api<{ items: SavedStrategyItem[] }>("/api/saved-strategies"),
    enabled: me.isSuccess,
  });

  const watchlist = useQuery({
    queryKey: ["watchlist"],
    queryFn: () => api<{ items: WatchlistItem[] }>("/api/watchlist"),
    enabled: me.isSuccess,
  });

  const uploads = useQuery({
    queryKey: ["uploads"],
    queryFn: () => api<{ items: UploadItem[] }>("/api/uploads"),
    enabled: me.isSuccess,
  });

  const history = useInfiniteQuery({
    queryKey: ["jobs"],
    queryFn: ({ pageParam }) =>
      api<{ items: JobView[]; next_cursor: string | null }>(
        pageParam
          ? `/api/jobs?limit=20&cursor=${encodeURIComponent(pageParam)}`
          : "/api/jobs?limit=20",
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled: me.isSuccess,
  });

  const historyItems = useMemo(
    () => history.data?.pages.flatMap((page) => page.items) ?? [],
    [history.data],
  );

  // Auto-select latest succeeded job on initial visit with no ?run=
  const jobId = useMemo(() => {
    if (selectedJobId) return selectedJobId;
    if (clearedSelection) return null;
    return historyItems.find((item) => item.status === "succeeded")?.id ?? null;
  }, [clearedSelection, historyItems, selectedJobId]);

  const job = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api<JobView>(`/api/jobs/${jobId}`),
    enabled: Boolean(jobId && me.isSuccess),
    refetchInterval: (query) => {
      if (document.hidden) return false;
      const status = query.state.data?.status;
      return status === "queued" || status === "running" ? 1500 : false;
    },
  });

  // Resume polling promptly when tab becomes visible
  useEffect(() => {
    const onVisibility = () => {
      if (
        !document.hidden &&
        jobId &&
        (job.data?.status === "queued" || job.data?.status === "running")
      ) {
        void queryClient.invalidateQueries({ queryKey: ["job", jobId] });
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [job.data?.status, jobId, queryClient]);

  useEffect(() => {
    const status = job.data?.status;
    if (
      status === "succeeded" ||
      status === "failed" ||
      status === "canceled"
    ) {
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    }
  }, [job.data?.id, job.data?.status, queryClient]);

  const summary = useQuery({
    queryKey: ["summary", jobId],
    queryFn: () => api<SummaryDocument>(`/api/jobs/${jobId}/summary`),
    enabled: Boolean(jobId && job.data?.status === "succeeded"),
    staleTime: Infinity,
  });

  const overview = useQuery({
    queryKey: ["overview", jobId],
    queryFn: () => api<OverviewDay[]>(`/api/jobs/${jobId}/overview`),
    enabled: Boolean(jobId && job.data?.status === "succeeded"),
    staleTime: Infinity,
  });

  const compare = useQuery({
    queryKey: ["compare", jobId, referenceId],
    queryFn: () =>
      api<CompareResponse>(
        `/api/compare?a=${encodeURIComponent(jobId ?? "")}&b=${encodeURIComponent(referenceId ?? "")}`,
      ),
    enabled: Boolean(jobId && referenceId && job.data?.status === "succeeded"),
    staleTime: Infinity,
  });

  // Determine default active day: lastFill day -> worstDay -> last day
  const defaultDay = useMemo(() => {
    const days = overview.data;
    if (!days || days.length === 0) return null;
    const lastFill = summary.data?.summary.lastFill;
    if (lastFill && days[lastFill.day]) {
      return days[lastFill.day].date;
    }
    const worstDay = summary.data?.summary.worstDay;
    if (worstDay && days.some((item) => item.date === worstDay)) {
      return worstDay;
    }
    return days[days.length - 1].date;
  }, [overview.data, summary.data]);

  const activeDay = useMemo(() => {
    const days = overview.data ?? [];
    if (day && days.some((item) => item.date === day)) {
      return day;
    }
    return defaultDay;
  }, [day, defaultDay, overview.data]);

  const dayQuery = useQuery({
    queryKey: ["day", jobId, activeDay],
    queryFn: () => api<DayPayload>(`/api/jobs/${jobId}/days/${activeDay}`),
    enabled: Boolean(jobId && activeDay && job.data?.status === "succeeded"),
    staleTime: Infinity,
  });

  // Default selected order: last fill event of the day (if current selection not in day)
  const effectiveSelected = useMemo(() => {
    const events = dayQuery.data?.events ?? [];
    if (
      selected !== null &&
      events.some((event) => event.orderId === selected)
    ) {
      return selected;
    }
    for (let i = events.length - 1; i >= 0; i -= 1) {
      if (events[i].kind === "fill") {
        return events[i].orderId;
      }
    }
    return null;
  }, [dayQuery.data?.events, selected]);

  // Sync URL query params (?run=...&day=...&event=...)
  useEffect(() => {
    if (!me.isSuccess || (jobId && job.isPending)) return;
    if (
      job.data?.status === "succeeded" &&
      (summary.isPending ||
        overview.isPending ||
        (activeDay && dayQuery.isPending))
    ) {
      return;
    }
    const next = new URLSearchParams();
    if (jobId) next.set("run", jobId);
    if (activeDay) next.set("day", activeDay);
    if (effectiveSelected !== null)
      next.set("event", String(effectiveSelected));
    if (next.toString() !== searchParams.toString()) {
      setSearchParams(next, { replace: true });
    }
  }, [
    activeDay,
    dayQuery.isPending,
    effectiveSelected,
    job.data?.status,
    job.isPending,
    jobId,
    me.isSuccess,
    overview.isPending,
    searchParams,
    setSearchParams,
    summary.isPending,
  ]);

  const currentSide = useMemo(
    () => ({
      compareKey: summary.data?.compareKey ?? "",
      benchmarkKey: summary.data?.benchmarkKey ?? "",
      dates: overview.data?.map((item) => item.date) ?? [],
    }),
    [overview.data, summary.data],
  );

  const referenceDecision = useMemo(() => {
    if (!referenceId) return null;
    if (compare.data) {
      return {
        overlay: compare.data.overlay,
        deltaOverlay: compare.data.delta_overlay,
        reason: compare.data.reason,
      };
    }
    const refJob = historyItems.find((item) => item.id === referenceId);
    if (!refJob) return null;
    return overlayCompatibility(currentSide, {
      compareKey: refJob.compare_key ?? "",
      benchmarkKey: refJob.benchmark_key ?? "",
      dates: refJob.dates ?? [],
    });
  }, [compare.data, currentSide, historyItems, referenceId]);

  const referenceSeries = useMemo(() => {
    if (!referenceId || !referenceDecision?.overlay) return null;
    if (mode === "delta" && !referenceDecision.deltaOverlay) return null;
    return compare.data?.overview ?? null;
  }, [compare.data?.overview, mode, referenceDecision, referenceId]);

  const activeDayOverview = useMemo(
    () => overview.data?.find((item) => item.date === activeDay),
    [activeDay, overview.data],
  );

  const overviewDays = overview.data ?? [];
  const activeDayIndex = overviewDays.findIndex(
    (item) => item.date === activeDay,
  );

  function handleSelectDay(nextDay: string) {
    setDay(nextDay);
    setSelected(null);
  }

  if (!me.isSuccess) {
    const destination = location.pathname + location.search + location.hash;
    return (
      <main className="page login-page">
        <section className="panel login-card">
          <div className="brand">
            <span className="mark" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <strong>回测工作台</strong>
          </div>
          <h1>量化回测工作台</h1>
          <p className="muted">
            请先通过 YPASS 登录后使用。界面所有时间均为美东时间（ET）。
          </p>
          {me.isPending ? (
            <p role="status">正在检查登录状态…</p>
          ) : (
            <p>
              <a
                className="btn-link primary"
                href={`/api/auth/login?next=${encodeURIComponent(destination)}`}
              >
                使用 YPASS 登录
              </a>
            </p>
          )}
        </section>
      </main>
    );
  }

  const period = lockedPeriod(form.strategyId, form.period);

  async function submit() {
    const result = validateSetup({ ...form, period });
    if (!result.ok) {
      setFieldError({ field: result.field, message: result.message });
      setMessage(result.message);
      return;
    }
    setFieldError(null);
    setMessage("");
    setSubmitting(true);
    try {
      const created = await api<{ id: string }>("/api/jobs", {
        method: "POST",
        body: JSON.stringify({
          label: form.label?.trim() ? form.label.trim() : null,
          data:
            form.source === "upload"
              ? { source: "upload", upload_id: form.uploadId }
              : {
                  source: "futu",
                  symbol: form.symbol,
                  period,
                  adjustment: form.adjustment,
                },
          start: form.start,
          end: form.end,
          capital: form.capital,
          fee_bps: form.feeBps,
          slippage_bps: form.slippageBps,
          strategy: { id: form.strategyId, params: strategyParams(form) },
        }),
      });
      setSelectedJobId(created.id);
      setClearedSelection(false);
      setDay(null);
      setSelected(null);
      setReferenceId(null);
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    } catch (error) {
      if (error instanceof ApiError) {
        const mapped = mapBackendField(error.details?.field);
        if (mapped) {
          setFieldError({ field: mapped, message: error.message });
        }
        setMessage(error.message);
      } else {
        setMessage(error instanceof Error ? error.message : "提交失败");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function importSymbols(codes: string[]) {
    try {
      const res = await api<WatchlistImportResponse>("/api/watchlist", {
        method: "POST",
        body: JSON.stringify({ symbols: codes }),
      });
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      await queryClient.invalidateQueries({ queryKey: ["symbol-search"] });
      if (res.imported.length > 0) {
        setForm((current) => ({ ...current, symbol: res.imported[0] }));
      }
      const parts: string[] = [];
      if (res.imported.length > 0)
        parts.push(`已导入 ${res.imported.length} 个标的`);
      if (res.skipped.length > 0)
        parts.push(`跳过 ${res.skipped.length} 个重复`);
      if (res.invalid.length > 0)
        parts.push(`忽略无效代码：${res.invalid.join(", ")}`);
      setMessage(parts.join("，") || "标的已在自选列表中");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "导入标的失败");
    }
  }

  async function deleteSymbol(code: string) {
    try {
      await api(`/api/watchlist/${encodeURIComponent(code)}`, {
        method: "DELETE",
      });
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      await queryClient.invalidateQueries({ queryKey: ["symbol-search"] });
      setMessage(`已移除标的 ${code}`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "移除标的失败");
    }
  }

  async function saveStrategy(name: string, description: string) {
    try {
      const created = await api<SavedStrategyItem>("/api/saved-strategies", {
        method: "POST",
        body: JSON.stringify({
          name,
          description: description || null,
          period,
          capital: form.capital,
          fee_bps: form.feeBps,
          slippage_bps: form.slippageBps,
          strategy: { id: form.strategyId, params: strategyParams(form) },
        }),
      });
      setActivePresetId(created.id);
      setMessage(`已保存策略「${created.name}」`);
      await queryClient.invalidateQueries({ queryKey: ["saved-strategies"] });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "保存策略失败");
    }
  }

  async function updateStrategy(id: string, name: string, description: string) {
    try {
      const updated = await api<SavedStrategyItem>(
        `/api/saved-strategies/${id}`,
        {
          method: "PUT",
          body: JSON.stringify({
            name,
            description: description || null,
            period,
            capital: form.capital,
            fee_bps: form.feeBps,
            slippage_bps: form.slippageBps,
            strategy: { id: form.strategyId, params: strategyParams(form) },
          }),
        },
      );
      setActivePresetId(updated.id);
      setMessage(`已更新策略「${updated.name}」`);
      await queryClient.invalidateQueries({ queryKey: ["saved-strategies"] });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "更新策略失败");
    }
  }

  function applyStrategy(preset: SavedStrategyItem) {
    setForm((current) =>
      setupFromJobConfig(
        current,
        {
          data: { period: preset.period },
          capital: preset.capital,
          fee_bps: preset.fee_bps,
          slippage_bps: preset.slippage_bps,
          strategy: { id: preset.strategy_id, params: preset.params },
        },
        preset.name,
      ),
    );
    setActivePresetId(preset.id);
    setFieldError(null);
    setMessage(`已载入策略「${preset.name}」`);
  }

  async function deleteStrategy(id: string) {
    try {
      await api(`/api/saved-strategies/${id}`, { method: "DELETE" });
      if (activePresetId === id) setActivePresetId(null);
      setMessage("已删除保存的策略");
      await queryClient.invalidateQueries({ queryKey: ["saved-strategies"] });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "删除策略失败");
    }
  }

  async function uploadFile(file: File, meta: UploadMeta) {
    const body = new FormData();
    body.set("file", file);
    body.set("symbol", meta.symbol || form.symbol || "US.SPY");
    body.set("timezone", meta.timezone || "America/New_York");
    body.set("time_semantics", meta.timeSemantics);
    body.set("adjustment", meta.adjustment);
    setFieldError(null);
    try {
      const created = await api<{
        id: string;
        period: string;
        first_date: string;
        last_date: string;
      }>("/api/uploads", {
        method: "POST",
        body,
      });
      setForm((current) => ({
        ...current,
        source: "upload",
        uploadId: created.id,
        period:
          created.period === "5m" || created.period === "1d"
            ? created.period
            : current.period,
        start: created.first_date || current.start,
        end: created.last_date || current.end,
      }));
      setMessage("已上传行情");
      await queryClient.invalidateQueries({ queryKey: ["uploads"] });
    } catch (error) {
      const text = error instanceof Error ? error.message : "上传失败";
      setFieldError({ field: "uploadId", message: text });
      setMessage(text);
    }
  }

  async function deleteUpload(uploadId: string) {
    try {
      await api(`/api/uploads/${uploadId}`, { method: "DELETE" });
      if (form.uploadId === uploadId) {
        setForm((current) => ({ ...current, uploadId: "" }));
      }
      setMessage("已删除上传行情");
      await queryClient.invalidateQueries({ queryKey: ["uploads"] });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "删除上传失败");
    }
  }

  async function rerunJob(id: string) {
    setMessage("");
    try {
      const created = await api<{ id: string }>(`/api/jobs/${id}/rerun`, {
        method: "POST",
      });
      setSelectedJobId(created.id);
      setClearedSelection(false);
      setDay(null);
      setSelected(null);
      setReferenceId(null);
      setMessage("已发起复跑");
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "复跑失败");
    }
  }

  async function cancelJob(id: string) {
    try {
      await api(`/api/jobs/${id}/cancel`, { method: "POST" });
      setMessage("已请求取消任务");
      await queryClient.invalidateQueries({ queryKey: ["job", id] });
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "取消失败");
    }
  }

  async function deleteJob(id: string) {
    try {
      await api(`/api/jobs/${id}`, { method: "DELETE" });
      if (jobId === id) {
        setSelectedJobId(null);
        setClearedSelection(true);
        setDay(null);
        setSelected(null);
      }
      if (referenceId === id) {
        setReferenceId(null);
      }
      setMessage("已删除回测记录");
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "删除失败");
    }
  }

  function openJob(id: string) {
    setSelectedJobId(id);
    setClearedSelection(false);
    setDay(null);
    setSelected(null);
    if (referenceId === id) {
      setReferenceId(null);
    }
  }

  function jumpToWorstDay() {
    const worst = summary.data?.summary.worstDay;
    if (worst) {
      handleSelectDay(worst);
    }
  }

  function jumpToLastFill() {
    const lastFill = summary.data?.summary.lastFill;
    const days = overview.data;
    if (lastFill && days && days[lastFill.day]) {
      setDay(days[lastFill.day].date);
      setSelected(null);
    }
  }

  const healthData = health.data;
  const workerOk = healthData?.worker.status === "ok";
  const futuOk = healthData?.futu.status === "ok";
  const isAdmin = me.data?.role === "admin";

  return (
    <>
      <header>
        <div className="top">
          <div className="brand">
            <span className="mark" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <strong>回测工作台</strong>
            {healthData ? (
              <div className="sys-badges" aria-label="系统状态">
                <span
                  className={`sys-badge ${futuOk ? "ok" : "warn"}`}
                  title={healthData.futu.detail ?? "富途行情已连接"}
                >
                  <i className="dot" />
                  富途 {futuOk ? "在线" : "离线"}
                </span>
                <span
                  className={`sys-badge ${workerOk ? "ok" : "warn"}`}
                  title={healthData.worker.detail ?? "Worker 运行正常"}
                >
                  <i className="dot" />
                  Worker {workerOk ? "正常" : "离线"}
                </span>
              </div>
            ) : null}
          </div>
          <div className="user-bar">
            <span className="muted">
              {me.data?.display_name || me.data?.username} · 美东时间（ET）
            </span>
            {isAdmin ? (
              <button
                type="button"
                className="btn-small"
                onClick={() => setFutuModalOpen(true)}
              >
                富途配置
              </button>
            ) : null}
            <button
              type="button"
              onClick={async () => {
                try {
                  const body = await api<{ redirect: string }>(
                    "/api/auth/logout",
                    { method: "POST" },
                  );
                  window.location.href = body.redirect;
                } catch (error) {
                  setMessage(
                    error instanceof Error ? error.message : "退出失败",
                  );
                }
              }}
            >
              退出
            </button>
          </div>
        </div>
      </header>

      <main className="page">
        <div className="layout">
          <SetupPanel
            form={form}
            onChange={(next) => {
              setForm(next);
              setFieldError(null);
            }}
            strategies={strategies.data ?? []}
            savedStrategies={savedStrategies.data?.items ?? []}
            activePresetId={activePresetId}
            watchlist={watchlist.data?.items ?? []}
            uploads={uploads.data?.items ?? []}
            health={health.data}
            job={job.data}
            submitting={submitting}
            message={message}
            fieldError={fieldError}
            onSubmit={() => void submit()}
            onUpload={(file, meta) => void uploadFile(file, meta)}
            onDeleteUpload={(id) => void deleteUpload(id)}
            onImportSymbols={importSymbols}
            onDeleteSymbol={deleteSymbol}
            onSaveStrategy={saveStrategy}
            onUpdateStrategy={updateStrategy}
            onApplyStrategy={applyStrategy}
            onDeleteStrategy={deleteStrategy}
            onCancelJob={(id) => void cancelJob(id)}
            onRerunJob={(id) => void rerunJob(id)}
          />

          <section className="main">
            {!jobId && historyItems.length === 0 ? (
              <section className="panel empty-hero">
                <h2>开始你的第一次回测</h2>
                <p className="muted">
                  在左侧搜索并导入美股 / ETF 标的（或切换至「我的上传」导入
                  CSV），选择并保存策略参数后，点击「运行回测」即可查看收益曲线、逐日复盘与成交详情。
                </p>
              </section>
            ) : null}

            <MetricsBar summaryDoc={summary.data} />

            <section className="panel" aria-labelledby="overview-title">
              <div className="panel-head">
                <div>
                  <h2 id="overview-title">回测表现</h2>
                  <p className="subline">
                    {summary.data?.labelB
                      ? `${summary.data.labelB} 对比 ${summary.data.labelA} · 点击曲线可切换复盘交易日`
                      : "提交或打开历史回测查看逐日曲线。"}
                  </p>
                </div>
                <div className="toolbar" role="group" aria-label="图表视图">
                  <button
                    type="button"
                    aria-pressed={mode === "pnl"}
                    onClick={() => setMode("pnl")}
                  >
                    累计盈亏
                  </button>
                  <button
                    type="button"
                    aria-pressed={mode === "delta"}
                    onClick={() => setMode("delta")}
                  >
                    相对基准
                  </button>
                  <button
                    type="button"
                    aria-pressed={mode === "draw"}
                    onClick={() => setMode("draw")}
                  >
                    回撤
                  </button>
                </div>
              </div>

              <div className="legend">
                {mode !== "delta" ? (
                  <span>
                    <i className="line blue" />{" "}
                    {summary.data?.labelA ?? "A · 基准"}
                  </span>
                ) : null}
                <span>
                  <i className="line" />{" "}
                  {mode === "delta"
                    ? "策略相对基准（B − A）"
                    : (summary.data?.labelB ?? "B · 策略")}
                </span>
                {referenceSeries ? (
                  <span>
                    <i className="line dashed" /> 参考结果叠加
                  </span>
                ) : null}
              </div>

              {referenceDecision &&
              !referenceDecision.deltaOverlay &&
              mode === "delta" ? (
                <p className="notice" role="status">
                  {referenceDecision.reason}
                </p>
              ) : null}

              <OverviewChart
                days={overviewDays}
                mode={mode}
                selectedDay={activeDay}
                reference={referenceSeries}
                onSelectDay={handleSelectDay}
              />

              <div className="day-controls">
                <div className="toolbar">
                  <button
                    type="button"
                    className="btn-small"
                    aria-label="前一日"
                    title="上一交易日"
                    disabled={activeDayIndex <= 0}
                    onClick={() => {
                      if (activeDayIndex > 0) {
                        handleSelectDay(overviewDays[activeDayIndex - 1].date);
                      }
                    }}
                  >
                    ◀
                  </button>
                  <label className="inline-label">
                    交易日
                    <select
                      aria-label="交易日"
                      value={activeDay ?? ""}
                      onChange={(event) => handleSelectDay(event.target.value)}
                    >
                      {overviewDays.map((item) => (
                        <option key={item.date} value={item.date}>
                          {item.date}
                        </option>
                      ))}
                    </select>
                  </label>
                  <button
                    type="button"
                    className="btn-small"
                    aria-label="后一日"
                    title="下一交易日"
                    disabled={
                      activeDayIndex < 0 ||
                      activeDayIndex >= overviewDays.length - 1
                    }
                    onClick={() => {
                      if (
                        activeDayIndex >= 0 &&
                        activeDayIndex < overviewDays.length - 1
                      ) {
                        handleSelectDay(overviewDays[activeDayIndex + 1].date);
                      }
                    }}
                  >
                    ▶
                  </button>
                </div>
                <div className="toolbar">
                  <button
                    type="button"
                    disabled={!summary.data?.summary.worstDay}
                    onClick={jumpToWorstDay}
                  >
                    查看策略最亏日
                  </button>
                  <button
                    type="button"
                    disabled={!summary.data?.summary.lastFill}
                    onClick={jumpToLastFill}
                  >
                    最近一次成交
                  </button>
                </div>
                {activeDayOverview ? (
                  <span className="subline">
                    当日策略净盈亏{" "}
                    <b className={`num ${tone(activeDayOverview.dailyPnl)}`}>
                      {signedMoney(activeDayOverview.dailyPnl)}
                    </b>
                  </span>
                ) : null}
              </div>
            </section>

            <ReviewPanel
              jobId={jobId}
              dayData={dayQuery.data}
              dayOverview={activeDayOverview}
              summaryDoc={summary.data}
              selected={effectiveSelected}
              onSelectOrder={setSelected}
              onStatusMessage={setMessage}
            />

            <HistoryPanel
              items={historyItems}
              hasMore={Boolean(history.hasNextPage)}
              loadingMore={history.isFetchingNextPage}
              currentJobId={jobId}
              currentSide={currentSide}
              currentNetPnl={summary.data?.summary.netPnl ?? null}
              referenceId={referenceId}
              referenceReason={
                mode !== "delta" ? (referenceDecision?.reason ?? null) : null
              }
              onOpen={openJob}
              onToggleReference={setReferenceId}
              onUseTemplate={(item) => {
                setForm((current) =>
                  setupFromJobConfig(current, item.config, item.label),
                );
                setActivePresetId(null);
                setMessage("已载入该任务参数作为模板");
              }}
              onRerun={(id) => void rerunJob(id)}
              onCancel={(id) => void cancelJob(id)}
              onDelete={(id) => void deleteJob(id)}
              onLoadMore={() => void history.fetchNextPage()}
            />
          </section>
        </div>
      </main>

      <FutuAdminModal
        open={isAdmin && futuModalOpen}
        onClose={() => setFutuModalOpen(false)}
      />
    </>
  );
}
