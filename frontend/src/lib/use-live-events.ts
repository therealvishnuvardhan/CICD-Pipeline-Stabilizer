"use client";

import { useEffect, useRef } from "react";
import { WS_URL, type LiveEvent } from "@/lib/api";

/** Calls `onEvent` for every live event from the backend. Reconnects with back-off. */
export function useLiveEvents(onEvent: (event: LiveEvent) => void) {
  const handler = useRef(onEvent);
  useEffect(() => {
    handler.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let delay = 1000;
    let closed = false;

    const connect = () => {
      socket = new WebSocket(WS_URL);
      socket.onopen = () => {
        delay = 1000;
      };
      socket.onmessage = (msg) => {
        try {
          handler.current(JSON.parse(msg.data as string) as LiveEvent);
        } catch {
          /* ignore malformed events */
        }
      };
      socket.onclose = () => {
        if (closed) return;
        retry = setTimeout(connect, delay);
        delay = Math.min(delay * 2, 30_000);
      };
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(retry);
      socket?.close();
    };
  }, []);
}
