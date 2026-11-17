import os
import json
import time
import random
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import chromadb
from dotenv import load_dotenv
from google import genai

load_dotenv()
ai_client = genai.Client()
db_client = chromadb.PersistentClient(path="./chroma_db")

collection = db_client.get_or_create_collection(
    name="enterprise_tickets",
    metadata={"hnsw:space": "cosine"}
)

data_dir = Path("data/jira_slice_0001/jira")
ids, documents, metadatas = [], [], []

def parse_jira_filename(doc_id):
    parts = doc_id.split("__")
    if len(parts) == 2:
        slug_parts = parts[1].split("-", 2) 
        if len(slug_parts) == 3:
            prefix = slug_parts[0].upper()
            ticket_num = slug_parts[1]
            ticket_key = f"{prefix}-{ticket_num}"
            ticket_type = "internal" if prefix == "INT" else "support" if prefix == "SUP" else "unknown"
            title = slug_parts[2].replace("-", " ").capitalize()
            return ticket_key, ticket_type, title
            
    return doc_id, "unknown", doc_id

ticket_schema = {
    "type": "OBJECT",
    "properties": {
        "tenant": {"type": "STRING", "description": "The name of the customer or tenant affected. Return 'none' if internal."},
        "environment": {"type": "STRING", "description": "The infrastructure environment, such as 'prod-us-west'."},
        "severity": {"type": "STRING", "enum": ["high", "normal"], "description": "Classify as 'high' if mentions of P0, Sev1, SLA breaches, or significant downtime."},
        "components": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "List of architectural services causing the root issue. If none, return ['general']."},
        "error_codes": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "CRITICAL: List of HTTP status codes or error states. If none, return ['none']."}
    },
    "required": ["tenant", "environment", "severity", "components", "error_codes"]
}

def normalize_metadata_string(text):
    # Converts to lowercase and strips all punctuation/hyphens
    return re.sub(r'[^a-z0-9]', '', str(text).lower())

def extract_rich_metadata(full_text, doc_id, max_retries=5):
    prompt = f"Ticket ID: {doc_id}\n\n{full_text}"
    base_wait = 2
    
    for attempt in range(max_retries):
        try:
            response = ai_client.models.generate_content(
                model='gemini-3.8-flash',
                contents=prompt,
                config={
                    'system_instruction': 'You are a site reliability engineering assistant. Extract system metadata from the following support ticket.',
                    'response_mime_type': 'application/json',
                    'response_json_schema': ticket_schema,
                },
            )

            metadata_dict = json.loads(response.text)

            # NORMALIZATION GUARDRAIL: Clean components and error codes before DB insertion
            if "components" in metadata_dict:
                metadata_dict["components"] = [normalize_metadata_string(c) for c in metadata_dict["components"]]
            if "error_codes" in metadata_dict:
                metadata_dict["error_codes"] = [normalize_metadata_string(e) for e in metadata_dict["error_codes"]]
                
            ticket_key, ticket_type, title = parse_jira_filename(doc_id)
            
            metadata_dict["ticket_key"] = ticket_key
            metadata_dict["doc_id"] = doc_id  
            metadata_dict["source_type"] = "jira"
            metadata_dict["ticket_type"] = ticket_type
            metadata_dict["title"] = title[:200] 
            
            return ticket_key, metadata_dict
            
        except Exception as e:
            error_str = str(e)
            if "503" in error_str or "429" in error_str:
                if attempt == max_retries - 1:
                    print(f"Max retries reached for {doc_id}. Skipping.")
                    raise e
                
                wait_time = (base_wait ** attempt) + random.uniform(0, 1)
                time.sleep(wait_time)
            else:
                raise e

def process_single_file(file_path):
    if file_path.stat().st_size == 0:
        return None
        
    with open(file_path, "r", encoding="utf-8") as f:
        full_text = f.read().strip()
        
    if not full_text:
        return None
        
    doc_id = file_path.stem
    
    try:
        ticket_key, metadata = extract_rich_metadata(full_text, doc_id)
        
        # Save the metadata as a JSON file right next to the text file for auditing
        # Create a dedicated audit directory if it doesn't exist
        audit_dir = Path("audit_logs")
        audit_dir.mkdir(parents=True, exist_ok=True)
        
        # Save the metadata as a JSON file inside the audit logs folder
        metadata_filepath = audit_dir / f"{file_path.stem}.json"
        with open(metadata_filepath, "w", encoding="utf-8") as json_file:
            json.dump(metadata, json_file, indent=4)


        print(f"Extracted metadata for: {ticket_key} (Saved to {metadata_filepath.name})")
        return {"id": doc_id, "document": full_text, "metadata": metadata}
    except Exception as e:
        print(f"Failed to process {doc_id}: {e}")
        return None

test_files = [f for f in data_dir.glob("*.txt") if f.stat().st_size > 0][:200]
print(f" Starting parallel ingestion test for {len(test_files)} files...")

with ThreadPoolExecutor(max_workers=5) as executor:
    results = list(executor.map(process_single_file, test_files))
    
for res in results:
    if res:
        ids.append(res["id"])
        documents.append(res["document"])
        metadatas.append(res["metadata"])
                
if ids:
    collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
    print(f"Upserted test batch. Total records in ChromaDB: {collection.count()}")