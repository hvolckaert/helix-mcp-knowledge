# Bilingual lexical retrieval probe

Nine translated questions lost six top-five hits on the fictional Orion corpus.
The other three moved from first to second. The unchanged `quartz-lock` control
remained first. The separate domain corpus deliberately matches the bilingual
glossary. All six English/Spanish pairs there ranked first in both languages.

These are small diagnostic samples. They cannot establish overall performance
in Spanish or the quality of generated answers. No ranking or glossary changes
were made. Hybrid and reranked model comparisons remain unmeasured.

## Reproduce from a source checkout

Use the installed CLI in the development environment. The two Orion runs share
one fresh index and require only the checkout. The optional domain run uses
a separate index with six distractors. Its generated corpus is distributed
separately as `K2-domain-input.zip`. To include that run, extract the archive
and set `DOMAIN_INPUT` to the extracted `domain-input` directory. The commands
leave the JSON reports in a temporary directory.

```bash
set -eu
out=$(mktemp -d)
for label in orion domain; do
  if [ "$label" = domain ] && [ -z "${DOMAIN_INPUT:-}" ]; then
    continue
  fi
  work="$out/$label"
  helix-mcp-knowledge init --workspace "$work"
  dst="$work/data/sources/bmc/official/synthetic"
  mkdir -p "$dst"
  if [ "$label" = orion ]; then
    cp evaluation/synthetic-corpus/*.md "$dst"
  else
    cp "$DOMAIN_INPUT"/*.md "$dst"
  fi
  helix-mcp-knowledge --config "$work/config/config.yaml" ingest "$dst" \
    --scope bmc_official --document-type other --recursive
done
helix-mcp-knowledge --config "$out/orion/config/config.yaml" evaluate-retrieval \
  evaluation/synthetic-baseline.json --top-k 5 --output "$out/base.json"
helix-mcp-knowledge --config "$out/orion/config/config.yaml" evaluate-retrieval \
  evaluation/bilingual/cross.json --top-k 5 --output "$out/cross.json"
if [ -n "${DOMAIN_INPUT:-}" ]; then
  helix-mcp-knowledge --config "$out/domain/config/config.yaml" evaluate-retrieval \
    evaluation/bilingual/paired.json --top-k 5 --output "$out/paired.json"
fi
echo "$out"
```

## Observed results

Helix MCP Knowledge 1.31.9 with nDCG v2, Python 3.12.3, SQLite 3.45.1,
Ubuntu on WSL. Default chunking used 600 target, 900 maximum and 80 overlap
tokens. Lexical retrieval and exact matching were enabled. The semantic and
reranking components were disabled. There were no paid API calls. Local compute
cost was not measured.

The tables use only the lexical measurements. Each query ran once after
mode warmup. Latencies are illustrative and depend on machine load. The first
two hit columns are counts. Language and category rows are separate slices
of the same cases. A term hit requires all expected terms in one chunk.

| Sample | Cases | Hits@1 | Hits@5 | MRR | Recall@5 | nDCG@5 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| base | 10 | 9 | 10 | 0.95 | 1.0 | 0.9631 | 2.141 | 2.83 |
| cross | 10 | 1 | 4 | 0.25 | 0.4 | 0.2893 | 2.027 | 2.704 |
| translations only | 9 | 0 | 3 | 0.1667 | 0.3333 | 0.2103 | 2.092 | 2.709 |
| paired | 12 | 12 | 12 | 1.0 | 1.0 | 1.0 | 2.143 | 2.796 |
| base / en | 9 | 8 | 9 | 0.9444 | 1.0 | 0.959 | 2.157 | 2.852 |
| base / es | 1 | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.829 | 1.829 |
| base / compatibility | 1 | 1 | 1 | 1.0 | 1.0 | 1.0 | 2.414 | 2.414 |
| base / concept | 2 | 2 | 2 | 1.0 | 1.0 | 1.0 | 2.213 | 2.324 |
| base / exact | 2 | 2 | 2 | 1.0 | 1.0 | 1.0 | 1.887 | 2.1 |
| base / multilingual | 1 | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.829 | 1.829 |
| base / procedure | 3 | 2 | 3 | 0.8333 | 1.0 | 0.877 | 2.581 | 2.988 |
| base / version | 1 | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.977 | 1.977 |
| cross / en | 2 | 1 | 1 | 0.5 | 0.5 | 0.5 | 1.718 | 1.825 |
| cross / es | 8 | 0 | 3 | 0.1875 | 0.375 | 0.2366 | 2.127 | 2.715 |
| cross / compatibility | 1 | 0 | 0 | 0.0 | 0.0 | 0.0 | 2.182 | 2.182 |
| cross / concept | 2 | 0 | 1 | 0.25 | 0.5 | 0.3155 | 2.027 | 2.086 |
| cross / exact | 2 | 1 | 1 | 0.5 | 0.5 | 0.5 | 2.122 | 2.593 |
| cross / multilingual | 1 | 0 | 0 | 0.0 | 0.0 | 0.0 | 1.837 | 1.837 |
| cross / procedure | 3 | 0 | 1 | 0.1667 | 0.3333 | 0.2103 | 2.162 | 2.693 |
| cross / version | 1 | 0 | 1 | 0.5 | 1.0 | 0.6309 | 1.768 | 1.768 |
| paired / en | 6 | 6 | 6 | 1.0 | 1.0 | 1.0 | 2.194 | 2.861 |
| paired / es | 6 | 6 | 6 | 1.0 | 1.0 | 1.0 | 2.143 | 2.484 |
| paired / synthetic-domain | 12 | 12 | 12 | 1.0 | 1.0 | 1.0 | 2.143 | 2.796 |

Pair each `cross-` ID with the original ID after removing the prefix. Evidence,
scope, category, difficulty and cutoff stayed fixed. Eight translations were
English to Spanish and one was Spanish to English.

| Original case IDs | Original rank | Cross rank |
|---|---:|---:|
| exact-en-001 | 1 | 1 |
| concept-en-001, version-en-001, procedure-en-003 | 1 | 2 |
| procedure-en-002 | 2 | Outside top five |
| procedure-en-001, compatibility-en-001, exact-en-002, multilingual-es-001, concept-en-002 | 1 | Outside top five |

For example, the Spanish pre-upgrade question missed the evidence containing
`horizon manifest` and `violet signature`. The English bulk-correction question
missed the Spanish evidence containing `dos revisores ficticios`. All 32 lexical
ranks matched the pre-fix run and the supplied reference reports.

## Corpus fingerprints

The JSON reports fingerprint each dataset's exact bytes. These repository
copies use LF line endings and a final newline. Corpus SHA-256 covers each
Markdown filename in ascending order, a zero byte, then that file's bytes,
concatenated across the directory.

| Corpus | Documents | Chunks | SHA-256 |
|---|---:|---:|---|
| Orion | 2 | 9 | `1000afe330265637dcb56ee229099aa32148cabeb5374b5436afa322cbe670ed` |
| Domain | 12 | 12 | `562cc950f7934bfc1795eccaf1243eec07fffedd475bc791ae96cf5983e0269b` |
