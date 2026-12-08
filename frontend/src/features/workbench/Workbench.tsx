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
  strategyDisplayName,
  strategyParams,
  validateSetup,
  type SetupInput,
  type StrategySchema,
} from "../../lib/form";
import {
  buildPlazaQuery,
  plazaItemToJobConfig,
  type PlazaFilters,
} from "../../lib/plaza";
import { MainKlineChart, OverviewChart } from "./charts";
import { FutuAdminModal } from "./FutuAdminModal";
import { HistoryPanel } from "./HistoryPanel";
import { MetricsBar } from "./MetricsBar";
import { ReviewPanel } from "./ReviewPanel";
import { SetupPanel, type SetupTab, type UploadMeta } from "./SetupPanel";
import { StrategyPlaza } from "./StrategyPlaza";
import { StrategyStudio } from "./StrategyStudio";
import { TradesTable } from "./TradesTable";
import type {
  ChartPayload,
  CompareResponse,
  DayPayload,
  JobView,
  OverviewDay,
  PlazaImportResponse,
  PlazaListResponse,
  PlazaStrategyItem,
  SavedStrategyItem,
  SummaryDocument,
  TradeScope,
  UploadItem,
  WatchlistImportResponse,
  WatchlistItem,
} from "./types";

type WorkspaceView = "chart" | "studio" | "plaza" | "history";
type ChartMode = "kline" | "pnl" | "delta" | "draw";
type TesterTab = "trades" | "review" | "history";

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
  paramsByStrategy: {},
};

export function Workbench() {
  const queryClient = useQueryClient();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialRun = searchParams.get("run");
  const initialDay = searchParams.get("day");
  const initialEvent = searchParams.get("event");

  const [view, setView] = useState<WorkspaceView>("chart");
  const [plazaFilters, setPlazaFilters] = useState<PlazaFilters>({});
  const [setupTab, setSetupTab] = useState<SetupTab>("market");
  const [inspectorOpen, setInspectorOpen] = useState(true);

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

  const [chartMode, setChartMode] = useState<ChartMode>("kline");
  const [showVolume, setShowVolume] = useState(true);
  const [showPosition, setShowPosition] = useState(true);
  const [showMarkers, setShowMarkers] = useState(true);
  const [testerTab, setTesterTab] = useState<TesterTab>(
    initialDay || initialEvent ? "review" : "trades",
  );

  const [tradeScope, setTradeScope] = useState<TradeScope>(
    searchParams.get("events") === "legs" ? "legs" : "portfolio",
  );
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

  const plazaBasePath = buildPlazaQuery({});
  const plazaPath = buildPlazaQuery(plazaFilters);
  const unfilteredPlaza = useQuery({
    queryKey: ["strategy-plaza", plazaBasePath],
    queryFn: ({ signal }) => api<PlazaListResponse>(plazaBasePath, { signal }),
    enabled: me.isSuccess,
  });
  const filteredPlaza = useQuery({
    queryKey: ["strategy-plaza", plazaPath],
    queryFn: ({ signal }) => api<PlazaListResponse>(plazaPath, { signal }),
    enabled: me.isSuccess && view === "plaza" && plazaPath !== plazaBasePath,
  });
  const plaza = plazaPath === plazaBasePath ? unfilteredPlaza : filteredPlaza;
  const plazaCount = unfilteredPlaza.data?.total ?? 0;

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

  const chartQuery = useQuery({
    queryKey: ["chart", jobId],
    queryFn: () => api<ChartPayload>(`/api/jobs/${jobId}/chart`),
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

  const effectiveSelected = useMemo(() => {
    const events =
      (tradeScope === "legs" ? dayQuery.data?.legEvents : undefined) ??
      dayQuery.data?.events ??
      [];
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
  }, [dayQuery.data, selected, tradeScope]);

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
    if (jobId && tradeScope === "legs") next.set("events", "legs");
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
    tradeScope,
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
    if (chartMode === "delta" && !referenceDecision.deltaOverlay) return null;
    return compare.data?.overview ?? null;
  }, [chartMode, compare.data?.overview, referenceDecision, referenceId]);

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

  function handleTradeScope(next: TradeScope) {
    if (next === tradeScope) return;
    setTradeScope(next);
    setSelected(null);
  }

  function handleSelectTrade(tradeDate: string, orderId: number | null) {
    setDay(tradeDate);
    setSelected(orderId);
  }

  if (!me.isSuccess) {
    const destination = location.pathname + location.search + location.hash;
    return (
      <main className="login-page">
        <section className="login-card">
          <div className="brand">
            <span className="mark" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <strong>回测工作台</strong>
          </div>
          <h1>量化回测终端</h1>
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

  const catalog = strategies.data ?? [];
  const definition = catalog.find((item) => item.id === form.strategyId);
  const period = lockedPeriod(definition, form.period);

  async function submit() {
    const result = validateSetup(form, definition);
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
          strategy: {
            id: form.strategyId,
            params: strategyParams(form, definition),
          },
        }),
      });
      setSelectedJobId(created.id);
      setTradeScope("portfolio");
      setClearedSelection(false);
      setDay(null);
      setSelected(null);
      setReferenceId(null);
      setView("chart");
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
          strategy: {
            id: form.strategyId,
            params: strategyParams(form, definition),
          },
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
            strategy: {
              id: form.strategyId,
              params: strategyParams(form, definition),
            },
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

  function applyStrategy(
    preset: SavedStrategyItem,
    feedback = `已载入策略「${preset.name}」`,
  ) {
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
        catalog,
      ),
    );
    setActivePresetId(preset.id);
    setFieldError(null);
    setMessage(feedback);
  }

  function openPlaza() {
    if (view !== "plaza") setMessage("");
    setView("plaza");
  }

  async function refreshPlazaAndPresets() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["strategy-plaza"] }),
      queryClient.invalidateQueries({ queryKey: ["saved-strategies"] }),
    ]);
  }

  async function shareSavedStrategy(preset: SavedStrategyItem) {
    try {
      const item = await api<PlazaStrategyItem>(plazaBasePath, {
        method: "POST",
        body: JSON.stringify({ source_preset_id: preset.id }),
      });
      setMessage(
        `已${preset.shared_id ? "同步" : "分享"}「${item.name}」到策略广场`,
      );
      await refreshPlazaAndPresets();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "分享策略失败");
    }
  }

  async function publishCurrentStrategy(name: string, description: string) {
    try {
      const item = await api<PlazaStrategyItem>(plazaBasePath, {
        method: "POST",
        body: JSON.stringify({
          name,
          description: description || null,
          period,
          capital: form.capital,
          fee_bps: form.feeBps,
          slippage_bps: form.slippageBps,
          strategy: {
            id: form.strategyId,
            params: strategyParams(form, definition),
          },
        }),
      });
      setMessage(`已发布「${item.name}」到策略广场`);
      await refreshPlazaAndPresets();
      return true;
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "发布策略失败");
      return false;
    }
  }

  async function importPlazaStrategy(item: PlazaStrategyItem) {
    try {
      const result = await api<PlazaImportResponse>(
        `${plazaBasePath}/${encodeURIComponent(item.id)}/import`,
        { method: "POST" },
      );
      applyStrategy(
        result.preset,
        `已添加「${result.preset.name}」到已保存策略`,
      );
      await refreshPlazaAndPresets();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "添加策略失败");
    }
  }

  function loadPlazaStrategy(item: PlazaStrategyItem) {
    setForm((current) =>
      setupFromJobConfig(
        current,
        plazaItemToJobConfig(item),
        item.name,
        catalog,
      ),
    );
    setActivePresetId(null);
    setFieldError(null);
    setInspectorOpen(true);
    setSetupTab("strategy");
    setView("chart");
    setMessage(`已从策略广场载入「${item.name}」`);
  }

  async function unshareStrategy(id: string) {
    try {
      await api(`${plazaBasePath}/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      setMessage("已取消分享策略");
      await refreshPlazaAndPresets();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "取消分享失败");
    }
  }

  async function deleteStrategy(id: string) {
    try {
      await api(`/api/saved-strategies/${id}`, { method: "DELETE" });
      if (activePresetId === id) setActivePresetId(null);
      setMessage("已删除保存的策略");
      await refreshPlazaAndPresets();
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
      setTradeScope("portfolio");
      setClearedSelection(false);
      setDay(null);
      setSelected(null);
      setReferenceId(null);
      setView("chart");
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
    setTradeScope("portfolio");
    setClearedSelection(false);
    setDay(null);
    setSelected(null);
    if (referenceId === id) {
      setReferenceId(null);
    }
    setView("chart");
  }

  function toggleReference(id: string | null) {
    setReferenceId(id);
    if (id) {
      setView("chart");
      if (chartMode === "kline") {
        setChartMode("pnl");
      }
    }
  }

  function jumpToWorstDay() {
    const worst = summary.data?.summary.worstDay;
    if (worst) {
      handleSelectDay(worst);
      setTesterTab("review");
    }
  }

  function jumpToLastFill() {
    const lastFill = summary.data?.summary.lastFill;
    const days = overview.data;
    if (lastFill && days && days[lastFill.day]) {
      setDay(days[lastFill.day].date);
      setTradeScope("portfolio");
      const fills = chartQuery.data?.fills ?? [];
      const latest = fills.length > 0 ? fills[fills.length - 1] : null;
      setSelected(latest ? latest.orderId : null);
    }
  }

  async function handleExportJson() {
    if (!jobId) return;
    try {
      const response = await fetch(`/api/jobs/${jobId}/export/result.json`);
      if (!response.ok) {
        setMessage("导出结果 JSON 失败");
        return;
      }
      const rawText = await response.text();
      const exported = JSON.parse(rawText) as SummaryDocument;
      const blob = new Blob([rawText], {
        type: "application/json;charset=utf-8",
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `backtest-${jobId}-result.json`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);

      const same =
        JSON.stringify(exported.summary) ===
        JSON.stringify(summary.data?.summary);
      setMessage(same ? "页面指标与导出结果一致" : "页面指标与导出结果不一致");
    } catch {
      setMessage("导出结果 JSON 失败");
    }
  }

  const healthData = health.data;
  const workerOk = healthData?.worker.status === "ok";
  const futuOk = healthData?.futu.status === "ok";
  const isAdmin = me.data?.role === "admin";
  const chartData = chartQuery.data;
  const chartFills = chartData?.fills ?? [];
  const markerFills =
    (tradeScope === "legs" ? chartData?.legFills : undefined) ?? chartFills;
  const activeSymbol =
    summary.data?.meta?.data?.symbol ?? job.data?.symbol ?? form.symbol;
  const activeStrategyLabel = strategyDisplayName(catalog, form.strategyId);
  const hasResult = Boolean(jobId && summary.data);
  const showLaunchpad = !jobId && historyItems.length === 0;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-left">
          <div className="brand">
            <span className="mark" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <strong>回测工作台</strong>
          </div>

          <nav className="primary-nav" aria-label="主工作区切换">
            <button
              type="button"
              className={`nav-tab ${view === "chart" ? "active" : ""}`}
              aria-current={view === "chart" ? "page" : undefined}
              onClick={() => setView("chart")}
            >
              图表工作台
            </button>
            <button
              type="button"
              className={`nav-tab ${view === "studio" ? "active" : ""}`}
              aria-current={view === "studio" ? "page" : undefined}
              onClick={() => setView("studio")}
            >
              策略工坊
              <span className="nav-count">{catalog.length}</span>
            </button>
            <button
              type="button"
              className={`nav-tab ${view === "plaza" ? "active" : ""}`}
              aria-current={view === "plaza" ? "page" : undefined}
              onClick={openPlaza}
            >
              策略广场
              {plazaCount > 0 ? (
                <span className="nav-count">{plazaCount}</span>
              ) : null}
            </button>
            <button
              type="button"
              className={`nav-tab ${view === "history" ? "active" : ""}`}
              aria-current={view === "history" ? "page" : undefined}
              onClick={() => setView("history")}
            >
              回测历史
              {historyItems.length > 0 ? (
                <span className="nav-count">{historyItems.length}</span>
              ) : null}
            </button>
          </nav>
        </div>

        <div className="topbar-right">
          {healthData ? (
            <div className="sys-badges" aria-label="系统状态">
              <span
                className={`sys-badge ${futuOk ? "ok" : "warn"}`}
                title={healthData.futu.detail ?? "在线行情已连接"}
              >
                <i className="dot" />
                行情 {futuOk ? "在线" : "离线"}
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

          <span className="user-meta">
            {me.data?.display_name || me.data?.username} · ET
          </span>
          {isAdmin ? (
            <button
              type="button"
              className="btn-small"
              onClick={() => setFutuModalOpen(true)}
            >
              行情源
            </button>
          ) : null}
          <button
            type="button"
            className="btn-small"
            onClick={async () => {
              try {
                const body = await api<{ redirect: string }>(
                  "/api/auth/logout",
                  { method: "POST" },
                );
                window.location.href = body.redirect;
              } catch (error) {
                setMessage(error instanceof Error ? error.message : "退出失败");
              }
            }}
          >
            退出
          </button>
        </div>
      </header>

      {view === "chart" ? (
        <div className="context-strip">
          <div className="context-items">
            <button
              type="button"
              className="ctx-chip"
              onClick={() => {
                setInspectorOpen(true);
                setSetupTab("market");
              }}
            >
              <span className="ctx-k">标的</span>
              <strong className="num">
                {form.source === "futu" ? form.symbol : "本地 CSV"}
              </strong>
            </button>
            <button
              type="button"
              className="ctx-chip"
              onClick={() => {
                setInspectorOpen(true);
                setSetupTab("market");
              }}
            >
              <span className="ctx-k">周期</span>
              <strong className="num">{period}</strong>
            </button>
            <button
              type="button"
              className="ctx-chip"
              onClick={() => {
                setInspectorOpen(true);
                setSetupTab("market");
              }}
            >
              <span className="ctx-k">区间</span>
              <strong className="num">
                {form.start} ~ {form.end}
              </strong>
            </button>
            <button
              type="button"
              className="ctx-chip ctx-chip-accent"
              onClick={() => setView("studio")}
            >
              <span className="ctx-k">策略</span>
              <strong>{activeStrategyLabel}</strong>
            </button>
            <button
              type="button"
              className="ctx-chip"
              onClick={() => {
                setInspectorOpen(true);
                setSetupTab("capital");
              }}
            >
              <span className="ctx-k">资金</span>
              <strong className="num">${form.capital.toLocaleString()}</strong>
            </button>
          </div>

          <div className="context-actions">
            {summary.data?.labelB ? (
              <span className="subline active-run-tag">
                当前结果：{summary.data.labelB}
              </span>
            ) : null}
            <button
              type="button"
              className="btn-small"
              onClick={() => setInspectorOpen((open) => !open)}
            >
              {inspectorOpen ? "收起配置" : "展开配置"}
            </button>
          </div>
        </div>
      ) : null}

      <main className="workspace-body">
        {view === "studio" ? (
          <StrategyStudio
            form={form}
            strategies={catalog}
            savedStrategies={savedStrategies.data?.items ?? []}
            activePresetId={activePresetId}
            fieldError={fieldError}
            message={message}
            submitting={submitting}
            onChange={(next) => {
              setForm(next);
              setFieldError(null);
            }}
            onSaveStrategy={saveStrategy}
            onUpdateStrategy={updateStrategy}
            onApplyStrategy={applyStrategy}
            onDeleteStrategy={deleteStrategy}
            onShareStrategy={shareSavedStrategy}
            onUnshareStrategy={unshareStrategy}
            onOpenPlaza={openPlaza}
            onRunAndInspect={() => void submit()}
          />
        ) : view === "plaza" ? (
          <StrategyPlaza
            form={form}
            strategies={catalog}
            initialDescription={
              savedStrategies.data?.items.find(
                (item) => item.id === activePresetId,
              )?.description
            }
            filters={plazaFilters}
            onFiltersChange={setPlazaFilters}
            listing={plaza.data}
            loading={plaza.isPending}
            listError={
              plaza.isError ? "加载策略广场失败，请刷新后重试。" : null
            }
            message={message}
            onPublish={publishCurrentStrategy}
            onImport={importPlazaStrategy}
            onLoad={loadPlazaStrategy}
            onUnshare={unshareStrategy}
          />
        ) : view === "history" ? (
          <div className="history-full">
            <HistoryPanel
              strategies={catalog}
              items={historyItems}
              hasMore={Boolean(history.hasNextPage)}
              loadingMore={history.isFetchingNextPage}
              currentJobId={jobId}
              currentSide={currentSide}
              currentNetPnl={summary.data?.summary.netPnl ?? null}
              referenceId={referenceId}
              referenceReason={
                chartMode !== "delta"
                  ? (referenceDecision?.reason ?? null)
                  : null
              }
              onOpen={openJob}
              onToggleReference={toggleReference}
              onUseTemplate={(item) => {
                setForm((current) =>
                  setupFromJobConfig(current, item.config, item.label, catalog),
                );
                setActivePresetId(null);
                setView("chart");
                setInspectorOpen(true);
                setSetupTab("strategy");
                setMessage("已载入该任务参数作为模板");
              }}
              onRerun={(id) => void rerunJob(id)}
              onCancel={(id) => void cancelJob(id)}
              onDelete={(id) => void deleteJob(id)}
              onLoadMore={() => void history.fetchNextPage()}
            />
          </div>
        ) : (
          <div
            className={`dock-grid ${inspectorOpen ? "" : "inspector-collapsed"}`}
          >
            <section className="stage">
              {showLaunchpad ? (
                <section className="launchpad" aria-label="欢迎引导">
                  <div className="launchpad-inner">
                    <span className="eyebrow">BACKTEST TERMINAL</span>
                    <h1>选择行情与策略，即刻在 K 线上验证买卖信号</h1>
                    <p className="muted">
                      支持富途、Massive、Tiingo 的美股 / ETF 历史行情与本地 CSV
                      导入。内置 {catalog.length || 8}{" "}
                      种策略模型与无代码规则构建器，双引擎逐根撮合并在主图直接标注每一笔成交。
                    </p>

                    <div className="launch-actions">
                      <button
                        type="button"
                        className="launch-card"
                        onClick={() => {
                          setForm((current) => ({
                            ...current,
                            source: "upload",
                          }));
                          setInspectorOpen(true);
                          setSetupTab("market");
                        }}
                      >
                        <strong>导入本地 CSV</strong>
                        <span>上传日线或 5 分钟行情，零配置快速跑通回测</span>
                      </button>
                      <button
                        type="button"
                        className="launch-card"
                        onClick={() => {
                          setForm((current) => ({
                            ...current,
                            strategyId: "rule_builder",
                          }));
                          setView("studio");
                        }}
                      >
                        <strong>打开规则构建器</strong>
                        <span>
                          自由组合 SMA / RSI / MACD / 布林带买卖条件与风控
                        </span>
                      </button>
                      <button
                        type="button"
                        className="launch-card"
                        onClick={() => {
                          setInspectorOpen(true);
                          setSetupTab("strategy");
                        }}
                      >
                        <strong>浏览内置策略</strong>
                        <span>
                          双均线、RSI 回归、布林带、唐奇安突破、定投与日内做 T
                        </span>
                      </button>
                      <button
                        type="button"
                        className="launch-card"
                        onClick={openPlaza}
                      >
                        <strong>策略广场</strong>
                        <span>浏览团队分享的策略方案，直接载入回测</span>
                      </button>
                    </div>

                    {catalog.length > 0 ? (
                      <div className="launch-strategies">
                        <span className="subline">快捷切换策略：</span>
                        <div className="toolbar">
                          {catalog.map((item) => (
                            <button
                              key={item.id}
                              type="button"
                              className={`pill-btn ${form.strategyId === item.id ? "active" : ""}`}
                              onClick={() => {
                                setForm((current) => ({
                                  ...current,
                                  strategyId: item.id,
                                }));
                                setInspectorOpen(true);
                                setSetupTab("strategy");
                              }}
                            >
                              {item.name}
                            </button>
                          ))}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </section>
              ) : (
                <>
                  <MetricsBar summaryDoc={summary.data} />

                  <section className="chart-pane" aria-labelledby="chart-title">
                    <div className="chart-toolbar">
                      <div className="chart-toolbar-left">
                        <h2 id="chart-title" className="sr-only">
                          回测表现
                        </h2>
                        <div
                          className="seg-group"
                          role="group"
                          aria-label="图表视图"
                        >
                          <button
                            type="button"
                            className="seg-btn"
                            aria-pressed={chartMode === "kline"}
                            onClick={() => setChartMode("kline")}
                          >
                            K 线与买卖点
                          </button>
                          <button
                            type="button"
                            className="seg-btn"
                            aria-pressed={chartMode === "pnl"}
                            onClick={() => setChartMode("pnl")}
                          >
                            累计盈亏
                          </button>
                          <button
                            type="button"
                            className="seg-btn"
                            aria-pressed={chartMode === "delta"}
                            onClick={() => setChartMode("delta")}
                          >
                            相对基准
                          </button>
                          <button
                            type="button"
                            className="seg-btn"
                            aria-pressed={chartMode === "draw"}
                            onClick={() => setChartMode("draw")}
                          >
                            回撤
                          </button>
                        </div>

                        {chartMode === "kline" && chartData ? (
                          <span className="subline num">
                            {chartData.resolution === "5m"
                              ? "5 分钟"
                              : chartData.resolution === "1d_agg"
                                ? "日 K 聚合"
                                : "日线"}{" "}
                            · {chartData.bars.length} 根 ·{" "}
                            {chartData.fills.length} 笔成交
                          </span>
                        ) : summary.data?.labelB ? (
                          <span className="subline">
                            {summary.data.labelB} 对比 {summary.data.labelA}
                          </span>
                        ) : null}
                      </div>

                      <div className="chart-toolbar-right">
                        {chartMode === "kline" ? (
                          <div className="toolbar">
                            <button
                              type="button"
                              className="btn-small"
                              aria-pressed={showMarkers}
                              onClick={() => setShowMarkers((v) => !v)}
                            >
                              买卖点
                            </button>
                            <button
                              type="button"
                              className="btn-small"
                              aria-pressed={showVolume}
                              onClick={() => setShowVolume((v) => !v)}
                            >
                              成交量
                            </button>
                            <button
                              type="button"
                              className="btn-small"
                              aria-pressed={showPosition}
                              onClick={() => setShowPosition((v) => !v)}
                            >
                              持仓
                            </button>
                          </div>
                        ) : (
                          <div className="legend">
                            {chartMode !== "delta" ? (
                              <span>
                                <i className="line blue" />{" "}
                                {summary.data?.labelA ?? "A · 基准"}
                              </span>
                            ) : null}
                            <span>
                              <i className="line" />{" "}
                              {chartMode === "delta"
                                ? "策略 − 基准"
                                : (summary.data?.labelB ?? "B · 策略")}
                            </span>
                            {referenceSeries ? (
                              <span>
                                <i className="line dashed" /> 参考叠加
                              </span>
                            ) : null}
                          </div>
                        )}
                      </div>
                    </div>

                    {referenceDecision &&
                    !referenceDecision.deltaOverlay &&
                    chartMode === "delta" ? (
                      <p className="notice chart-notice" role="status">
                        {referenceDecision.reason}
                      </p>
                    ) : null}

                    {chartMode === "kline" ? (
                      chartData && chartData.bars.length > 0 ? (
                        <>
                          {chartData.resolution === "1d_agg" ? (
                            <p className="chart-notice subline">
                              5 分钟区间共 {chartData.totalBars} 根，主图已按日
                              K 聚合展示；点击任意 K
                              线或在下方「逐日复盘与回放」查看当日 5 分钟明细。
                            </p>
                          ) : null}
                          <MainKlineChart
                            symbol={activeSymbol}
                            resolution={chartData.resolution}
                            bars={chartData.bars}
                            fills={markerFills}
                            selectedOrder={selected}
                            showVolume={showVolume}
                            showPosition={showPosition}
                            showMarkers={showMarkers}
                            onSelectBar={handleSelectTrade}
                          />
                        </>
                      ) : (
                        <div className="chart-placeholder">
                          <p className="muted">
                            {job.data?.status === "running" ||
                            job.data?.status === "queued"
                              ? "回测运行中，完成后将自动渲染 K 线与买卖信号…"
                              : "正在加载行情 K 线…"}
                          </p>
                        </div>
                      )
                    ) : (
                      <OverviewChart
                        days={overviewDays}
                        mode={chartMode}
                        selectedDay={activeDay}
                        reference={referenceSeries}
                        onSelectDay={(nextDay) => {
                          handleSelectDay(nextDay);
                          setTesterTab("review");
                        }}
                      />
                    )}
                  </section>

                  <section className="tester-pane" aria-label="策略测试器">
                    <div className="tester-head">
                      <div
                        className="tester-tabs"
                        role="tablist"
                        aria-label="结果分析标签"
                      >
                        <button
                          type="button"
                          role="tab"
                          aria-selected={testerTab === "trades"}
                          className={`tester-tab ${testerTab === "trades" ? "active" : ""}`}
                          onClick={() => setTesterTab("trades")}
                        >
                          全部成交
                          <span className="nav-count">{chartFills.length}</span>
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={testerTab === "review"}
                          className={`tester-tab ${testerTab === "review" ? "active" : ""}`}
                          onClick={() => setTesterTab("review")}
                        >
                          逐日复盘与回放
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={testerTab === "history"}
                          className={`tester-tab ${testerTab === "history" ? "active" : ""}`}
                          onClick={() => setTesterTab("history")}
                        >
                          历史与叠加
                          <span className="nav-count">
                            {historyItems.length}
                          </span>
                        </button>
                      </div>

                      <div className="toolbar">
                        <button
                          type="button"
                          className="btn-small"
                          disabled={!hasResult}
                          onClick={() => void handleExportJson()}
                        >
                          导出结果 JSON
                        </button>
                        {hasResult ? (
                          <a
                            className="btn-link btn-small"
                            href={`/api/jobs/${jobId}/export/trades.csv`}
                            download={`backtest-${jobId}-trades.csv`}
                          >
                            导出成交 CSV
                          </a>
                        ) : (
                          <span className="btn-link btn-small disabled">
                            导出成交 CSV
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="tester-body">
                      {testerTab === "trades" ? (
                        <TradesTable
                          fills={chartFills}
                          legFills={chartData?.legFills}
                          scope={tradeScope}
                          onScopeChange={handleTradeScope}
                          selectedOrder={selected}
                          onSelectTrade={(tradeDate, orderId) => {
                            handleSelectTrade(tradeDate, orderId);
                            if (chartMode !== "kline") {
                              setChartMode("kline");
                            }
                          }}
                        />
                      ) : testerTab === "review" ? (
                        <ReviewPanel
                          jobId={jobId}
                          dayData={dayQuery.data}
                          dayOverview={activeDayOverview}
                          overviewDays={overviewDays}
                          activeDay={activeDay}
                          activeDayIndex={activeDayIndex}
                          selected={effectiveSelected}
                          canJumpWorst={Boolean(summary.data?.summary.worstDay)}
                          canJumpLastFill={Boolean(
                            summary.data?.summary.lastFill,
                          )}
                          onSelectDay={handleSelectDay}
                          onJumpWorstDay={jumpToWorstDay}
                          onJumpLastFill={jumpToLastFill}
                          onSelectOrder={setSelected}
                          scope={tradeScope}
                          onScopeChange={handleTradeScope}
                        />
                      ) : (
                        <HistoryPanel
                          strategies={catalog}
                          items={historyItems}
                          hasMore={Boolean(history.hasNextPage)}
                          loadingMore={history.isFetchingNextPage}
                          currentJobId={jobId}
                          currentSide={currentSide}
                          currentNetPnl={summary.data?.summary.netPnl ?? null}
                          referenceId={referenceId}
                          referenceReason={
                            chartMode !== "delta"
                              ? (referenceDecision?.reason ?? null)
                              : null
                          }
                          onOpen={openJob}
                          onToggleReference={toggleReference}
                          onUseTemplate={(item) => {
                            setForm((current) =>
                              setupFromJobConfig(
                                current,
                                item.config,
                                item.label,
                                catalog,
                              ),
                            );
                            setActivePresetId(null);
                            setInspectorOpen(true);
                            setSetupTab("strategy");
                            setMessage("已载入该任务参数作为模板");
                          }}
                          onRerun={(id) => void rerunJob(id)}
                          onCancel={(id) => void cancelJob(id)}
                          onDelete={(id) => void deleteJob(id)}
                          onLoadMore={() => void history.fetchNextPage()}
                        />
                      )}
                    </div>
                  </section>
                </>
              )}
            </section>

            {inspectorOpen ? (
              <SetupPanel
                form={form}
                activeTab={setupTab}
                onTabChange={setSetupTab}
                onChange={(next) => {
                  setForm(next);
                  setFieldError(null);
                }}
                strategies={catalog}
                savedStrategies={savedStrategies.data?.items ?? []}
                activePresetId={activePresetId}
                watchlist={watchlist.data?.items ?? []}
                uploads={uploads.data?.items ?? []}
                health={health.data}
                job={job.data}
                submitting={submitting}
                message={message}
                fieldError={fieldError}
                onOpenStudio={() => setView("studio")}
                onSubmit={() => void submit()}
                onUpload={(file, meta) => void uploadFile(file, meta)}
                onDeleteUpload={(id) => void deleteUpload(id)}
                onImportSymbols={importSymbols}
                onDeleteSymbol={deleteSymbol}
                onSaveStrategy={saveStrategy}
                onUpdateStrategy={updateStrategy}
                onApplyStrategy={applyStrategy}
                onDeleteStrategy={deleteStrategy}
                onShareStrategy={shareSavedStrategy}
                onUnshareStrategy={unshareStrategy}
                onOpenPlaza={openPlaza}
                onCancelJob={(id) => void cancelJob(id)}
                onRerunJob={(id) => void rerunJob(id)}
              />
            ) : null}
          </div>
        )}
      </main>

      <FutuAdminModal
        open={isAdmin && futuModalOpen}
        onClose={() => setFutuModalOpen(false)}
      />
    </div>
  );
}
