# LPS account enrichment fields

Give it an account list, the company it is for, and that company's website. It reads the
company's ICP, picks **10 enrichment fields that matter to that company** (including ones
that rule accounts out), and adds them to location, employees and tech stack.

You get a **Sumble × {company}** page with one Account enrichment box, and a CSV with your
original columns kept.

Run it with `lps-account-brief` (1.3.0 or later) and the enrichment shows up as a box and
tab in the brief, whichever you run first.

Needs the Sumble MCP: https://docs.sumble.com/api/mcp. It asks before spending more than
500 credits.
