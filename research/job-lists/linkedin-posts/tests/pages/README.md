# Messages pages for the tests

These pages are written by hand in the shape of LinkedIn's messaging page (the element and class names the reader
looks for), with invented people and words. They were not saved from a real LinkedIn page: nobody's inbox was
available when the reader was built. Before the reader is trusted on a real account, run
`messages_reader.py --probe` on the real page and compare what it prints with these.

| File | What it shows |
|---|---|
| `list.html` | The conversation list: two unread conversations (one with a count of 2), one read, one unread without an address |
| `thread_unread.html` | A conversation: the account's own message, then two new ones from the other person |
| `thread_second.html` | A conversation with one message from the other person and none of the account's own |
| `sign_in.html` | LinkedIn's sign-in page, shown in place of the messages |
