/**
 * The shared stream reader behind `apiStream`: media type check, UTF-8
 * decoding across chunk boundaries, and cancel on an early exit.
 */

import { mediaType, streamText } from "@/session/stream";

type FakeBody = ReadableStream<Uint8Array> & { cancelled: boolean; released: boolean };

/** A body that hands out the given chunks; enough of ReadableStream for the reader. */
function bodyOf(chunks: Uint8Array[]): FakeBody {
  const queue = [...chunks];
  const body = {
    cancelled: false,
    released: false,
    cancel: async () => {
      body.cancelled = true;
    },
    getReader: () => ({
      read: async () => {
        const value = queue.shift();
        return value === undefined ? { done: true, value: undefined } : { done: false, value };
      },
      cancel: async () => {
        body.cancelled = true;
      },
      releaseLock: () => {
        body.released = true;
      },
    }),
  };
  return body as unknown as FakeBody;
}

function reply(contentType: string | null, body: FakeBody | null, status = 200): Response {
  return {
    status,
    ok: true,
    headers: { get: (name: string) => (name.toLowerCase() === "content-type" ? contentType : null) },
    body,
  } as unknown as Response;
}

async function collect(chunks: AsyncIterable<string>): Promise<string[]> {
  const out: string[] = [];
  for await (const chunk of chunks) out.push(chunk);
  return out;
}

const bytes = (text: string) => new TextEncoder().encode(text);

describe("mediaType", () => {
  it.each([
    ["application/x-ndjson", "application/x-ndjson"],
    ["Application/X-NDJSON; charset=utf-8", "application/x-ndjson"],
    [" text/event-stream ;charset=UTF-8", "text/event-stream"],
    [null, ""],
  ])("reads %p as %p", (value, expected) => {
    expect(mediaType(value)).toBe(expected);
  });
});

describe("streamText", () => {
  it("keeps a character whole when its bytes span two chunks", async () => {
    const euro = bytes("€"); // three bytes
    const body = bodyOf([bytes('{"a":"x'), euro.slice(0, 1), euro.slice(1), bytes('"}\n')]);
    const text = (await collect(streamText(reply("application/x-ndjson", body), "application/x-ndjson"))).join("");
    expect(text).toBe('{"a":"x€"}\n');
    expect(body.released).toBe(true);
    expect(body.cancelled).toBe(false);
  });

  it("accepts parameters and any case in the reply's Content-Type", async () => {
    const body = bodyOf([bytes("data: hi\n\n")]);
    const chunks = streamText(reply("Text/Event-Stream; charset=utf-8", body), "text/event-stream");
    expect(await collect(chunks)).toEqual(["data: hi\n\n"]);
  });

  it.each([["text/html"], [null]])(
    "refuses a %p reply before any text and cancels its body",
    (contentType) => {
      const body = bodyOf([bytes("<html>")]);
      expect(() => streamText(reply(contentType, body, 200), "application/x-ndjson")).toThrow(
        expect.objectContaining({ status: 200, detail: "unexpected_content_type" }),
      );
      expect(body.cancelled).toBe(true);
    },
  );

  it("refuses a reply with no body", () => {
    expect(() => streamText(reply("application/x-ndjson", null, 204), "application/x-ndjson")).toThrow(
      expect.objectContaining({ status: 204, detail: "unexpected_content_type" }),
    );
  });

  it("cancels the stream when the caller leaves the loop early", async () => {
    const body = bodyOf([bytes("one\n"), bytes("two\n"), bytes("three\n")]);
    for await (const chunk of streamText(reply("application/x-ndjson", body), "application/x-ndjson")) {
      expect(chunk).toBe("one\n");
      break;
    }
    expect(body.cancelled).toBe(true);
    expect(body.released).toBe(true);
  });

  it("passes a read failure, such as an abort, to the caller", async () => {
    const body = bodyOf([]);
    const failing = {
      ...body,
      getReader: () => ({
        read: async () => {
          throw new DOMException("The operation was aborted.", "AbortError");
        },
        cancel: async () => {},
        releaseLock: () => {},
      }),
    } as unknown as FakeBody;
    await expect(collect(streamText(reply("application/x-ndjson", failing), "application/x-ndjson"))).rejects.toMatchObject({
      name: "AbortError",
    });
  });
});
