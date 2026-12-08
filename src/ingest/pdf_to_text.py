"""Extract text from the PDF, one record per page.
Usage: python ingest/pdf_to_text.py [PDF_PATH] [OUT_DIR]
"""
import json
import sys
import os

curr_dir = os.getcwd()
root_dir = os.path.dirname(curr_dir)
data_dir = os.path.join(root_dir, "data")

import argparse
from utils import extract_pages


def init_ops(inp_path, out_path):
    if inp_path is None:
        print("No input path provided. Terminating...")
        sys.exit(1)
    if not os.path.exists(inp_path):
        print("Input path does not exist. Terminating...")
        sys.exit(1)
    if not os.path.exists(out_path):
        print("Output path does not exist. Creating...")
        os.makedirs(out_path)


def main(inp_path=None, out_path=data_dir):
    init_ops(inp_path, out_path)
    
    pages = extract_pages(inp_path)

    # with open(out_dir / "pages.jsonl", "w", encoding="utf-8") as f:
    #     for p in pages:
    #         f.write(json.dumps(p, ensure_ascii=False) + "\n")

    # with open(out_dir / "full.txt", "w", encoding="utf-8") as f:
    #     for p in pages:
    #         f.write(f"=== Page {p['page']} ===\n{p['text']}\n")

    # empty = [p["page"] for p in pages if not p["text"].strip()]
    # chars = sum(len(p["text"]) for p in pages)
    # print(f"{len(pages)} pages, {chars:,} chars, {len(empty)} empty pages {empty}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-path", type=str, default=None)
    parser.add_argument("--output-path", type=str, default=data_dir)
    args = parser.parse_args()
    main(args.input_path, args.output_path)