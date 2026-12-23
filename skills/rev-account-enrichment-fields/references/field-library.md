# Choosing and writing the 10 fields

## Patterns

Start from the ICP line, then find the pattern that measures it.

| ICP says | Field | Measure |
|---|---|---|
| "We replace X" | Legacy or rival systems in use | job posts naming those slugs, 12 months |
| "We sit on top of Y" | Required platform in place | job posts naming Y |
| "Works best on cloud Z" | Z's share of cloud | Z posts / all cloud posts |
| "Deals start when they migrate" | Migration under way | posts naming both old and new platform |
| "We sell to teams of N" | Size of the buying team | `job_function` `people_count` |
| "We help lean teams" | Team as % of headcount | `people_concentration` |
| "They outgrow it when they hire" | Buying team growth | `people_count_growth_1y` |
| "They already use us somewhere" | Existing footprint | all-time posts naming the product |

**Rule-outs** (at least 2):

| ICP says | Rules out when |
|---|---|
| No integration with a system | that system has real usage, not one stray mention |
| They build it themselves | developers are a very high share of headcount |
| Budget is already committed elsewhere | sustained hiring for the rival approach |
| Too small | employees or revenue under the floor |
| Not the real buyer | IT services or staffing firm: it hires for its clients |

Use a threshold (5 posts, say) for anything that rules an account out. One post is noise.

## fields.json

```
{"company", "website", "list_name",
 "icp": {"summary": "2 sentences", "sources": [{"label", "url"}]},
 "fields": [10 of these]}
```

| Key | Meaning |
|---|---|
| `key`, `label` | id, and a short column name |
| `group` | `fit`, `timing` or `disqualifier` |
| `format` | `int`, `pct` (0 to 1), `growth`, `flag` or `text` |
| `why` | one or two sentences: what a rep does with this |
| `icp_line`, `icp_url` | the ICP statement behind it, and where it is |
| `how` | how it is measured, shown on the page |
| `inputs` | name -> `{type, term, metric, since?, granularity?}` |
| `value` | expression over the input names |
| `strong`, `strong_label` | when it counts as a match, in code and in words |
| `fail`, `fail_label` | rule-outs only: when it removes the account |
| `generic` | `true` for a field any vendor could use (2 at most) |

`inputs` are the `entities` of `FindMatchAndEnrichOrganizations`. Types: `technology`,
`technology_category` (needs `granularity: "aggregate"`), `job_function`, `project`, and
`advanced_query` such as `technology IN ('a','b')`, which counts several at once for the
price of one. Set `since` to 12 months ago for usage counts. Each metric costs 1 credit
per matched account.

**Expressions** allow arithmetic, one comparison at a time joined by `and`/`or`, `x if y
else z`, `in`, `min`, `max` and `round`. Besides the field's inputs they can use `value`,
`employees`, `revenue_musd`, `posts`, `country`, `industry`, `tags`, `is_services`, `org`
and `org_domain`. Those cost nothing extra. Guard ratios: `a / (a + b) if a + b >= 5 else
None`.
