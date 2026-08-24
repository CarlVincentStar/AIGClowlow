// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RadioCardGroup } from "./RadioCardGroup";

describe("RadioCardGroup", () => {
  it("uses a labelled native radiogroup and arrow-key selection", () => {
    const onChange = vi.fn();
    render(
      <RadioCardGroup
        legend="改写强度"
        value="standard"
        onChange={onChange}
        options={[
          { value: "light", label: "轻度", description: "少量调整" },
          { value: "standard", label: "标准", description: "均衡调整" },
        ]}
      />,
    );
    const group = screen.getByRole("radiogroup", { name: "改写强度" });
    expect(group).toBeVisible();
    const standard = screen.getByRole("radio", { name: /标准/ });
    expect(standard).toBeChecked();
    fireEvent.keyDown(standard, { key: "ArrowLeft" });
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledWith("light");
  });
});
