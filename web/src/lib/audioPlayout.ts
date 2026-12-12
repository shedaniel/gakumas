/** Times are in AudioContext seconds. Plan from decoded sample counts since packet
 * timestamps reflect encoder delivery (which can itself come in bursts). */
const START = 0.28;
const MIN_TARGET = 0.26;
const MAX_TARGET = 0.40;
const MAX_QUEUE = 0.60;
const MIN_SCHEDULE = 0.012;
const FADE = 0.004;

export class AudioPlayout {
  next = 0;
  target = START;
  underruns = 0;
  dropped = 0;

  private average = START;
  private shrinkAt = 0;
  private catchingUp = false;
  private fadeOutAt = 0;

  /** Leave the old tail fade in place after a decoder reset or discarded audio. */
  interrupt() {
    this.fadeOutAt = 0;
  }

  schedule(now: number, duration: number, sampleRate: number) {
    const lead = this.next - now;
    // A stopped browser clock or a very late burst can leave stale audio behind.
    // Discard one contiguous run until the queue drains, never alternate play/drop.
    if (lead + duration > MAX_QUEUE || (this.catchingUp && lead > this.target)) {
      this.catchingUp = true;
      this.dropped++;
      this.interrupt();
      return null;
    }
    this.catchingUp = false;

    let speed = 1;
    if (!this.next || lead < MIN_SCHEDULE) {
      if (this.next) {
        this.underruns++;
        this.target = Math.min(MAX_TARGET, this.target + 0.04);
      }
      // A delayed packet is often followed by the entire missing burst. Reserve
      // room for the previous average backlog instead of buffering it twice.
      const refill = this.next ? Math.max(0.16, this.target - this.average) : this.target;
      this.shrinkAt = now + 20;
      this.average = this.target;
      this.next = Math.round((now + refill) * sampleRate) / sampleRate;
      this.interrupt();
    } else {
      if (now >= this.shrinkAt) {
        this.target = Math.max(MIN_TARGET, this.target - 0.01);
        this.shrinkAt = now + 5;
      }
      // Average over ~1 s to ignore ordinary packet bursts. Correct persistent clock
      // skew or excess buffering gently, with a 30 ms dead band and ±0.5% speed cap.
      this.average += (lead - this.average) * Math.min(1, duration);
      const error = this.average - this.target;
      const drift = Math.max(0, Math.abs(error) - 0.03);
      speed += Math.sign(error) * Math.min(0.0045, drift / 6);
    }

    const start = this.next;
    // Quantize to whole output samples, so adjacent sources meet on the same frame.
    const length = Math.max(1, Math.round(duration * sampleRate / speed)) / sampleRate;
    this.next = Math.round((start + length) * sampleRate) / sampleRate;
    const fade = Math.min(FADE, length / 3);
    const cancelFade = this.fadeOutAt;
    this.fadeOutAt = this.next - fade;
    return { start, end: this.next, rate: duration / length, fade, cancelFade };
  }
}
