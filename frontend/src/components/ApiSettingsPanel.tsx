import { useEffect, useState } from "react";
import { api, USING_MOCK } from "../api";
import type { RewriteProviderMode, RuntimeSettings } from "../types";
import { Badge, Button, FieldLabel, Input, Panel, SectionHeader, cx } from "./ui";

export function ApiSettingsPanel() {
  const [settings, setSettings] = useState<RuntimeSettings | null>(null);
  const [provider, setProvider] = useState<RewriteProviderMode>("mock");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("");
  const [qualityCheck, setQualityCheck] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getSettings()
      .then((current) => {
        if (cancelled) return;
        setSettings(current);
        setProvider(current.rewrite_provider);
        setBaseUrl(current.rewrite_api_base_url);
        setModel(current.rewrite_model);
        setQualityCheck(current.rewrite_quality_check);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "读取 API 设置失败");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function saveSettings() {
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const next = await api.updateSettings({
        rewrite_provider: provider,
        rewrite_api_base_url: baseUrl.trim(),
        rewrite_api_key: apiKey.trim() || undefined,
        rewrite_model: model.trim() || undefined,
        rewrite_quality_check: qualityCheck,
      });
      setSettings(next);
      setProvider(next.rewrite_provider);
      setBaseUrl(next.rewrite_api_base_url);
      setModel(next.rewrite_model);
      setQualityCheck(next.rewrite_quality_check);
      setApiKey("");
      setMessage("API 设置已保存");
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存 API 设置失败");
    } finally {
      setSaving(false);
    }
  }

  async function clearKey() {
    // Removing the saved secret makes provider_a unusable, so clearing also drops
    // back to Mock. Sends the explicit clear flag; the panel then reflects
    // "密钥未配置". The raw key is never stored client-side, only this signal.
    setSaving(true);
    setError(null);
    setMessage(null);
    setTestResult(null);
    try {
      const next = await api.updateSettings({
        rewrite_provider: "mock",
        rewrite_api_base_url: baseUrl.trim(),
        rewrite_model: model.trim() || undefined,
        rewrite_quality_check: qualityCheck,
        clear_rewrite_api_key: true,
      });
      setSettings(next);
      setProvider(next.rewrite_provider);
      setBaseUrl(next.rewrite_api_base_url);
      setModel(next.rewrite_model);
      setApiKey("");
      setMessage("已清除本地保存的 API Key（已切回 Mock）");
    } catch (e) {
      setError(e instanceof Error ? e.message : "清除 API Key 失败");
    } finally {
      setSaving(false);
    }
  }

  async function testConnection() {
    setTesting(true);
    setError(null);
    setMessage(null);
    setTestResult(null);
    try {
      const result = await api.testConnection({
        rewrite_provider: provider,
        rewrite_api_base_url: baseUrl.trim(),
        rewrite_api_key: apiKey.trim() || undefined,
        rewrite_model: model.trim() || undefined,
      });
      setTestResult({ ok: result.ok, message: result.message });
    } catch (e) {
      setTestResult({ ok: false, message: e instanceof Error ? e.message : "测试连接失败" });
    } finally {
      setTesting(false);
    }
  }

  const isMock = provider === "mock";
  const keyLabel = settings?.rewrite_api_key_configured ? "密钥已配置" : "密钥未配置";
  const modeLabel = USING_MOCK ? "前端内置 Mock" : isMock ? "后端 Mock" : "第三方 API";

  return (
    <Panel className="space-y-4">
      <SectionHeader
        eyebrow="运行设置"
        title="API 设置"
        action={
          <div className="flex rounded-lg border border-slate-200 bg-slate-50 p-1 text-sm">
            <button
              type="button"
              onClick={() => setProvider("mock")}
              className={cx(
                "rounded-md px-3 py-1.5 transition",
                isMock ? "bg-brand-600 text-white shadow-sm" : "text-slate-600 hover:bg-white",
              )}
            >
              Mock
            </button>
            <button
              type="button"
              onClick={() => setProvider("provider_a")}
              className={cx(
                "rounded-md px-3 py-1.5 transition",
                !isMock ? "bg-brand-600 text-white shadow-sm" : "text-slate-600 hover:bg-white",
              )}
            >
              第三方 API
            </button>
          </div>
        }
      />

      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="brand">{modeLabel}</Badge>
        <Badge tone={settings?.rewrite_api_key_configured ? "success" : "neutral"}>{keyLabel}</Badge>
      </div>

      <div className="grid gap-3 md:grid-cols-[1fr_220px]">
        <label className="space-y-1">
          <FieldLabel>Base URL</FieldLabel>
          <Input
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            disabled={isMock}
            placeholder="https://vendor.example/api"
          />
        </label>
        <label className="space-y-1">
          <FieldLabel>API Key</FieldLabel>
          <Input
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            disabled={isMock}
            type="password"
            placeholder={settings?.rewrite_api_key_configured ? "留空沿用已有密钥" : "填写后保存"}
          />
        </label>
      </div>

      <label className="block space-y-1">
        <FieldLabel>模型名（OpenAI 兼容）</FieldLabel>
        <Input
          value={model}
          onChange={(e) => setModel(e.target.value)}
          disabled={isMock}
          placeholder="deepseek-chat"
          className="max-w-xs"
        />
      </label>

      <div className="flex flex-wrap gap-2">
        <Button type="button" tone="brand" variant="solid" onClick={saveSettings} disabled={saving || testing}>
          {saving ? "保存中…" : "保存设置"}
        </Button>
        <Button type="button" onClick={testConnection} disabled={saving || testing}>
          {testing ? "测试中…" : "测试连接"}
        </Button>
        {settings?.rewrite_api_key_configured && (
          <Button
            type="button"
            tone="danger"
            variant="soft"
            onClick={clearKey}
            disabled={saving || testing}
            title="抹除后端内存中已保存的 API Key，并切回 Mock 模式"
          >
            清除密钥
          </Button>
        )}
      </div>

      {testResult && (
        <p
          className={cx(
            "rounded-lg px-4 py-2 text-xs",
            testResult.ok ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700",
          )}
        >
          {testResult.ok ? "✓ " : "✗ "}
          {testResult.message}
        </p>
      )}

      <label className="flex items-center gap-2 text-sm text-slate-600">
        <input
          type="checkbox"
          checked={qualityCheck}
          onChange={(e) => setQualityCheck(e.target.checked)}
          className="rounded border-slate-300"
        />
        启用改写质量检查
      </label>

      {USING_MOCK && (
        <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-700">
          当前由前端 Mock 接管请求；用 `./start.sh` 默认模式启动时，第三方 API 设置会连接到本地后端。
        </p>
      )}
      {message && <p className="text-xs text-emerald-700">{message}</p>}
      {error && <p className="rounded-lg bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>}
    </Panel>
  );
}
