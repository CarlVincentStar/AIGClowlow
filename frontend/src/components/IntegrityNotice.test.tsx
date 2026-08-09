// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { IntegrityModal, IntegrityNoticeButton } from "./IntegrityNotice";

describe("IntegrityModal", () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  afterEach(() => {
    cleanup();
  });

  it("is a labelled modal dialog that keeps keyboard focus and closes with Escape", async () => {
    render(<IntegrityModal />);

    const dialog = await screen.findByRole("dialog", { name: "使用前须知 · 学术诚信" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAccessibleDescription();
    expect(dialog).toHaveTextContent("不保证规避任何检测系统");
    expect(dialog).toHaveTextContent("核对事实、数据与引用");
    expect(dialog).toHaveTextContent("完全由 AI 生成且没有实质性人类输入的论文不在适用范围内");

    const confirm = screen.getByRole("button", { name: "我已阅读并理解" });
    await waitFor(() => expect(confirm).toHaveFocus());

    fireEvent.keyDown(dialog, { key: "Tab" });
    expect(confirm).toHaveFocus();

    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("restores focus to the element that requested the notice", async () => {
    render(
      <>
        <IntegrityNoticeButton />
        <IntegrityModal />
      </>,
    );

    fireEvent.click(await screen.findByRole("button", { name: "我已阅读并理解" }));
    const trigger = screen.getByRole("button", { name: "重新查看诚信说明" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = await screen.findByRole("dialog", { name: "使用前须知 · 学术诚信" });
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(trigger).toHaveFocus());
  });
});
