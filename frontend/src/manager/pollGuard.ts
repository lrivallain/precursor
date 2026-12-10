// The bookkeeping that keeps the 3 s poll from undoing an action: a poll that
// started before an action applied its snapshot reads the state from before
// it, so its result is dropped. And a failing poll is reported once, not on
// every tick.

/** Generations of the snapshot: bumped when an action starts and when it applies its own. */
export class Generations {
  private current = 0;
  private applied = 0;

  /** A poll starts: the generation its result belongs to. */
  ticket(): number {
    return this.current;
  }

  actionStarted(): void {
    this.current++;
  }

  /** An action's snapshot was applied: older polls are stale from now on. */
  actionApplied(): void {
    this.current++;
    this.applied = this.current;
  }

  /** Whether a poll that took `ticket` must be dropped. */
  isStale(ticket: number): boolean {
    return ticket < this.applied;
  }
}

/** The last poll failure, so the same one isn't shown again every tick. */
export class PollFailures {
  private last = "";

  /** Records a failure; true when it is new (show it), false when already shown. */
  failed(message: string): boolean {
    if (message === this.last) return false;
    this.last = message;
    return true;
  }

  /** A poll succeeded: the next failure shows again. */
  succeeded(): void {
    this.last = "";
  }
}
