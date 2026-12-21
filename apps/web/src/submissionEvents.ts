import { authFetch } from "./api";

export async function streamSubmissionEvents(
  submissionId: string,
  onEvent: (type: string, payload: Record<string, unknown>, lastId: string) => void,
  signal: AbortSignal,
) {
  let lastId = "";
  const decoder = new TextDecoder();
  while (!signal.aborted) {
    const headers: Record<string, string> = { Accept: "text/event-stream" };
    if (lastId) headers["Last-Event-ID"] = lastId;
    let response: Response;
    try {
      response = await authFetch(`/submissions/${submissionId}/events`, { headers, signal });
    } catch {
      if (signal.aborted) return;
      await new Promise((resolve) => setTimeout(resolve, 1500));
      continue;
    }
    if (!response.ok || !response.body) return;
    const reader = response.body.getReader();
    let buffer = "";
    let terminal = false;
    try {
      while (!signal.aborted) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary = buffer.indexOf("\n\n");
        while (boundary >= 0) {
          const block = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const lines = block.split(/\r?\n/);
          let eventType = "message";
          let eventId = "";
          const dataLines: string[] = [];
          for (const line of lines) {
            if (line.startsWith("event:")) eventType = line.slice(6).trim();
            else if (line.startsWith("id:")) eventId = line.slice(3).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          if (eventId) lastId = eventId;
          if (dataLines.length) {
            try {
              onEvent(eventType, JSON.parse(dataLines.join("\n")), eventId);
            } catch {
              // ignore malformed event
            }
            if (eventType === "done" || eventType === "error") terminal = true;
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
    } finally {
      reader.releaseLock();
    }
    if (terminal) return;
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
}
