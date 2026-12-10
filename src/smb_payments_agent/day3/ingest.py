"""Day 3 ingest: policies/*.md -> chunks -> embeddings -> policy_chunks table.

Run:  uv run python src/smb_payments_agent/day3/ingest.py              # rebuild the vector table
      uv run python src/smb_payments_agent/day3/ingest.py --dry-run    # just show the chunks
      uv run python src/smb_payments_agent/day3/ingest.py --max-chars 300   # experiment with chunk size
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]          # project root
POLICY_DIR = ROOT / "policies"
SCHEMA = Path(__file__).with_name("schema.sql")


def chunk_markdown(path: Path, max_chars: int = 1200) -> list[dict]:
    """Split one policy file into chunks along its '## ' sections.

    * One section = one chunk, because a section is one complete rule.
    * A section longer than max_chars is split by paragraph, repeating the last
      paragraph at the start of the next piece (overlap keeps context).
    * Each chunk starts with 'Title > Section' so it still makes sense on its own.
    """
    text = path.read_text(encoding="utf-8")
    title = re.search(r"^# (.+)$", text, re.MULTILINE).group(1).strip()
    sections = re.split(r"^## ", text, flags=re.MULTILINE)[1:]  # drop the title/disclaimer part

    chunks = []
    for section in sections:
        heading, _, body = section.partition("\n")
        heading = heading.strip()
        paragraphs = [p.strip() for p in body.strip().split("\n\n") if p.strip()]

        pieces, current = [], []
        for para in paragraphs:
            if current and len("\n\n".join(current + [para])) > max_chars:
                pieces.append(current)
                current = [current[-1]]          # overlap: carry the last paragraph over
            current.append(para)
        if current:
            pieces.append(current)

        for piece in pieces:
            chunks.append({
                "source": path.name,
                "heading": heading,
                "chunk_index": len(chunks),
                "content": f"{title} > {heading}\n\n" + "\n\n".join(piece),
            })
    return chunks


def load_all(max_chars: int) -> list[dict]:
    chunks = []
    for path in sorted(POLICY_DIR.glob("*.md")):
        chunks.extend(chunk_markdown(path, max_chars))
    return chunks


def main() -> None:
    max_chars = 1200
    if "--max-chars" in sys.argv:
        max_chars = int(sys.argv[sys.argv.index("--max-chars") + 1])

    chunks = load_all(max_chars)
    sizes = [len(c["content"]) for c in chunks]
    print(f"{len(chunks)} chunks from {len({c['source'] for c in chunks})} files "
          f"(max_chars={max_chars}, sizes {min(sizes)}-{max(sizes)} chars, avg {sum(sizes)//len(sizes)})")

    if "--dry-run" in sys.argv:
        for c in chunks:
            first_line = c["content"].split("\n\n", 2)[1][:70]
            print(f"  [{c['source']} #{c['chunk_index']}] {c['heading']:<38} {len(c['content']):>4} ch | {first_line}...")
        return

    from smb_payments_agent.day2.db import connect
    from smb_payments_agent.day3.embed import EMBED_DIM, EMBED_MODEL, embed, to_pgvector

    print(f"Embedding with {EMBED_MODEL} ({EMBED_DIM} dims)...")
    vectors = embed([c["content"] for c in chunks])

    with connect() as conn:
        conn.execute(SCHEMA.read_text().replace("{dim}", str(EMBED_DIM)))
        with conn.cursor() as cur:
            cur.executemany(
                "insert into policy_chunks (source, heading, chunk_index, content, embedding, embed_model) "
                "values (%s, %s, %s, %s, %s::vector, %s)",
                [(c["source"], c["heading"], c["chunk_index"], c["content"], to_pgvector(v), EMBED_MODEL)
                 for c, v in zip(chunks, vectors)],
            )
        counts = conn.execute(
            "select source, count(*) as n from policy_chunks group by source order by source"
        ).fetchall()
    print("Stored in policy_chunks:")
    for r in counts:
        print(f"  {r['source']:<24} {r['n']} chunks")


if __name__ == "__main__":
    main()
