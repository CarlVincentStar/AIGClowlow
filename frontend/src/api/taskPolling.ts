import type { ApiClient } from "./client";
import type { TaskStatusResponse } from "../types";

export class TaskPollingCancelled extends Error {
  constructor() {
    super("Task polling cancelled");
    this.name = "TaskPollingCancelled";
  }
}

interface PollTaskOptions {
  intervalMs?: number;
  retryIntervalMs?: number;
  timeoutMs?: number;
  maxConsecutiveErrors?: number;
  isCancelled?: () => boolean;
  onUpdate?: (task: TaskStatusResponse) => void;
  failedMessage?: string;
  timeoutMessage?: string;
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function pollTaskUntilTerminal(
  apiClient: ApiClient,
  taskId: string,
  options: PollTaskOptions = {},
): Promise<TaskStatusResponse> {
  const intervalMs = options.intervalMs ?? 700;
  const retryIntervalMs = options.retryIntervalMs ?? 1200;
  const timeoutMs = options.timeoutMs ?? 90_000;
  const maxConsecutiveErrors = options.maxConsecutiveErrors ?? 3;
  const startedAt = Date.now();
  let consecutiveErrors = 0;

  while (true) {
    if (options.isCancelled?.()) {
      throw new TaskPollingCancelled();
    }
    if (Date.now() - startedAt > timeoutMs) {
      throw new Error(options.timeoutMessage ?? "任务处理超时，请稍后再试。");
    }

    let task: TaskStatusResponse;
    try {
      task = await apiClient.getTask(taskId);
    } catch (error) {
      if (error instanceof TaskPollingCancelled) {
        throw error;
      }
      consecutiveErrors += 1;
      if (consecutiveErrors >= maxConsecutiveErrors) {
        throw error instanceof Error ? error : new Error("轮询任务失败");
      }
      await wait(retryIntervalMs);
      continue;
    }

    if (options.isCancelled?.()) {
      throw new TaskPollingCancelled();
    }
    consecutiveErrors = 0;
    options.onUpdate?.(task);

    if (task.status === "completed" || task.status === "completed_with_errors") {
      return task;
    }
    if (task.status === "failed") {
      throw new Error(
        task.error
          ? `${options.failedMessage ?? "任务处理失败"}：${task.error}`
          : options.failedMessage ?? "任务处理失败，请稍后再试。",
      );
    }

    await wait(intervalMs);
  }
}
