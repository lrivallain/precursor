- **A scheduled topic run waits for the topic to be free.** It no longer starts
  beside a reply or a sub-session turn in the same topic: it waits within the
  scheduled run timeout, then is recorded as *skipped*. It holds the topic for
  its whole run, and a run you stop is no longer recorded as an error.
