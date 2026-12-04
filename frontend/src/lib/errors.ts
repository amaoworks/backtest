export interface ErrorGuidance {
  title: string;
  action: string;
  canRetry: boolean;
}

export function describeJobError(
  code: string | null | undefined,
  message: string | null | undefined,
  jobId?: string | null,
): ErrorGuidance {
  switch (code) {
    case "DATA_INSUFFICIENT":
      return {
        title: message || "所选区间行情不完整",
        action: "缩短区间或更换日期",
        canRetry: false,
      };
    case "DATA_SOURCE_UNAVAILABLE":
      return {
        title: message || "富途行情服务暂不可用",
        action: "稍后重试，或改用 CSV",
        canRetry: true,
      };
    case "FUTU_PERMISSION_DENIED":
      return {
        title: message || "富途账号没有该标的/周期的行情权限",
        action: "联系管理员",
        canRetry: false,
      };
    case "FUTU_QUOTA_EXCEEDED":
      return {
        title: message || "富途历史 K 线额度已用完",
        action: "使用已缓存的标的，或等待额度恢复",
        canRetry: false,
      };
    case "INSUFFICIENT_CAPITAL":
      return {
        title: message || "初始资金不足以买入设定的底仓",
        action: "提高资金或降低底仓",
        canRetry: false,
      };
    case "JOB_TIMEOUT":
      return {
        title: message || "回测超时",
        action: "缩短区间",
        canRetry: true,
      };
    case "INTERRUPTED":
      return {
        title: message || "服务重启导致任务中断",
        action: "点击重试",
        canRetry: true,
      };
    case "ENGINE_ERROR":
    case "INTERNAL":
      return {
        title: message || `回测引擎出错${jobId ? `（任务号 ${jobId}）` : ""}`,
        action: jobId
          ? `联系管理员并提供任务号 ${jobId}`
          : "联系管理员并提供任务号",
        canRetry: true,
      };
    default:
      return {
        title: message || "任务执行失败",
        action: "检查参数或稍后重试",
        canRetry: true,
      };
  }
}
