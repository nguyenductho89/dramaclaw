import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { JsonTree } from "@/components/json-tree/JsonTree";

const VALUE = {
  model: "deepseek-v4-pro",
  messages: [{ role: "user", content: "extract characters" }],
  output: '{"characters":[{"name":"Maya"}]}',
};

describe("JsonTree", () => {
  it("shows keys and values expanded to the default depth", () => {
    render(<JsonTree value={VALUE} />);
    expect(screen.getByText("deepseek-v4-pro")).toBeInTheDocument();
    expect(screen.getByText("messages")).toBeInTheDocument();
    // depth 2 is collapsed by default
    expect(screen.queryByText("extract characters")).not.toBeInTheDocument();
  });

  it("toggles one key open and closed", async () => {
    const user = userEvent.setup();
    render(<JsonTree value={VALUE} />);
    const toggle = screen.getByRole("button", { name: /^0/ });
    await user.click(toggle);
    expect(screen.getByText("extract characters")).toBeInTheDocument();
    await user.click(toggle);
    expect(screen.queryByText("extract characters")).not.toBeInTheDocument();
  });

  it("parses strings that hold JSON into a tree", () => {
    render(<JsonTree value={VALUE} expandDepth={99} />);
    expect(screen.getByText("JSON 字符串")).toBeInTheDocument();
    expect(screen.getByText("Maya")).toBeInTheDocument();
  });

  it("collapses everything when remounted with a low depth", () => {
    render(<JsonTree value={VALUE} expandDepth={0} />);
    expect(screen.queryByText("deepseek-v4-pro")).not.toBeInTheDocument();
  });
});
