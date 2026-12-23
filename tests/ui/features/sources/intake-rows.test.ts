import { beforeEach, describe, expect, it } from "vitest";
import { setActiveLocale } from "@/i18n";
import { parseUrlLines, validateRows, type IntakeRow } from "@/features/sources/intake-rows";

beforeEach(() => setActiveLocale("en"));

const urlRow = (value: string, id = value): IntakeRow => ({ id, kind: "url", value, error: null });

describe("intake link validation", () => {
  it("accepts RedNote / Xiaohongshu links like the engine does", () => {
    const rows = validateRows([
      urlRow("http://xhslink.com/o/MScK95iymB"),
      urlRow("https://www.xiaohongshu.com/explore/64a1b2c3d4e5f6a7b8c9d0e1?xsec_token=x"),
      urlRow("https://www.rednote.com/explore/64a1b2c3d4e5f6a7b8c9d0e1"),
      urlRow("https://www.bilibili.com/video/BV1x"),
      urlRow("https://v.douyin.com/abc/"),
    ]);
    expect(rows.map((r) => r.error)).toEqual([null, null, null, null, null]);
  });
  it("names every supported platform when a link is refused", () => {
    expect(validateRows([urlRow("https://example.com/v")])[0].error).toBe("Only Bilibili, Douyin or RedNote links are supported");
  });
  it("keeps only the links from pasted share text", () => {
    const shared = "66 小红书 刚蒸好的大馒头 http://xhslink.com/o/MScK95iymB 复制本条信息，打开【小红书】App查看精彩内容！\nhttps://www.bilibili.com/video/BV1x";
    expect(parseUrlLines(shared)).toEqual(["http://xhslink.com/o/MScK95iymB", "https://www.bilibili.com/video/BV1x"]);
  });
  it("still reports words pasted without any link", () => {
    expect(parseUrlLines("notalink\n  \nfoo bar")).toEqual(["notalink", "foo", "bar"]);
  });
});
