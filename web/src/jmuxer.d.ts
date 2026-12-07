declare module "jmuxer" {
  type JMuxerBufferError = { type: "video" | "audio"; name: string; error?: string };
  type JMuxerOptions = {
    node: HTMLVideoElement | string;
    mode?: "video" | "audio" | "both";
    flushingTime?: number;
    maxDelay?: number;
    clearBuffer?: boolean;
    fps?: number;
    live?: boolean;
    debug?: boolean;
    onError?: (data: JMuxerBufferError) => void;
    onReady?: () => void;
  };
  export default class JMuxer {
    constructor(options: JMuxerOptions);
    feed(data: { video?: Uint8Array; duration?: number }): void;
    reset(): void;
    destroy(): void;
  }
}
