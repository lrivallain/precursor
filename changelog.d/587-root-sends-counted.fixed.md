- **A send to a sub-session tree's root counts against its budget.**
  `send_to_session` to the conversation at the top of a tree now spends one of
  the tree's `sub_sessions_max_tree_turns`, like a send to a child, and is
  refused once they are spent, so a tree can't run on by driving its root.
