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
  it.each([
    "https://www.tiktok.com/@a/video/7301234567890123456", "https://vt.tiktok.com/ZSabc123/", "https://m.facebook.com/watch/?v=1234567890123",
    "https://fb.watch/aBcD_1234/", "https://www.youtube.com/watch?v=jNQXAC9IVRw", "https://youtu.be/jNQXAC9IVRw",
  ])("accepts %s", (link) => {
    expect(validateRows([urlRow(link)])[0].error).toBeNull();
  });
  it.each(["https://tiktok.com.evil.com/x", "https://notyoutube.com/watch?v=jNQXAC9IVRw", "https://x.youtu.be/a"])("refuses %s", (link) => {
    expect(validateRows([urlRow(link)])[0].error).not.toBeNull();
  });
  it("names every supported platform when a link is refused", () => {
    expect(validateRows([urlRow("https://example.com/v")])[0].error).toBe("Only Bilibili, Douyin, RedNote, TikTok, Facebook or YouTube links are supported");
  });
  it("keeps only the links from pasted share text", () => {
    const shared = "66 小红书 刚蒸好的大馒头 http://xhslink.com/o/MScK95iymB 复制本条信息，打开【小红书】App查看精彩内容！\nhttps://www.bilibili.com/video/BV1x";
    expect(parseUrlLines(shared)).toEqual(["http://xhslink.com/o/MScK95iymB", "https://www.bilibili.com/video/BV1x"]);
  });
  it("still reports words pasted without any link", () => {
    expect(parseUrlLines("notalink\n  \nfoo bar")).toEqual(["notalink", "foo", "bar"]);
  });
});
