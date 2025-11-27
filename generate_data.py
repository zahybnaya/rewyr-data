import json
import os
import random
import uuid
import csv
from datetime import datetime, timedelta

# Create base directory
base_output_dir = "rewyr_poc_data"
os.makedirs(base_output_dir, exist_ok=True)

# --- HELPER: GENERATE TIMESTAMP ---
def get_iso_time(base_time, offset_ms=0):
    return (base_time + timedelta(milliseconds=offset_ms)).isoformat() + "Z"

def generate_id():
    return str(uuid.uuid4())

# --- HELPER: GENERATE CODE FILES ---
def generate_agent_code(agent_def, project_id, output_path):
    os.makedirs(output_path, exist_ok=True)
    
    # 1. Generate wyr_metadata.py
    metadata_content = f"""# Auto-generated metadata for script execution
# Generated from generate_data.py

PROJECT_ID = {project_id}
PROJECT_NAME = "{agent_def['name'].lower().replace(' ', '_').replace('&', 'and')}"

# Output directory for benchmark results
OUTPUT_DIRECTORY = '/tmp/rewyr_benchmarks/{project_id}/{agent_def['agent_id']}_exec.csv'

# Workflow to atom mapping
WORKFLOW_ATOMS = {{
    "{agent_def['agent_id']}": {[f'"{atom["id"]}"' for atom in agent_def['atoms']]}
}}
"""
    with open(os.path.join(output_path, "wyr_metadata.py"), "w") as f:
        f.write(metadata_content)

    # 2. Generate templates.py
    templates_content = "# Auto-generated atom templates\n# Generated from generate_data.py\n\n"
    
    for atom in agent_def["atoms"]:
        # Sanitize atom ID for variable name if necessary (assuming IDs are safe)
        safe_id = atom["id"].replace("-", "_")
        
        system_prompt = atom["prompts"].get("system", "N/A")
        user_prompt = atom["prompts"].get("user", "")
        
        # Combine system and user prompts into one template
        full_template = f"System: {system_prompt}\n\nUser: {user_prompt}"
        
        templates_content += f'_template_{safe_id} = """{full_template}"""\n\n'

    with open(os.path.join(output_path, "templates.py"), "w") as f:
        f.write(templates_content)

    # 3. Generate atoms.py
    atoms_content = """from wyr.harness.runtime_atom import RuntimeAtom
from wyr_runtime import templates
from wyr_runtime.wyr_record import write_output
import functools

# Auto-generated atom registry
# Generated from generate_data.py
__WYR_ATOMS = {}

"""
    
    for atom in agent_def["atoms"]:
        safe_id = atom["id"].replace("-", "_")
        
        # Determine provider
        model = atom.get("model", "unknown")
        provider = "openai" if "gpt" in model else "anthropic" if "claude" in model else "custom"
        if atom["type"] == "tool":
            provider = "tool"
        elif atom["type"] == "code":
            provider = "code_execution"

        # Format configuration properly
        config_str = json.dumps(atom.get("configuration", {}))
        
        atoms_content += f"""__WYR_ATOMS["{atom['id']}"] = RuntimeAtom(
    model_name="{model}",
    provider="{provider}",
    prompt_template=getattr(templates, "_template_{safe_id}"),
    configuration={config_str}
)
"""
    
    atoms_content += """
def get_atom(atom_id):
    \"\"\"Get an atom by ID from the registry.\"\"\"
    return __WYR_ATOMS.get(atom_id)
"""

    with open(os.path.join(output_path, "atoms.py"), "w") as f:
        f.write(atoms_content)

    # 4. Generate __init__.py (empty)
    with open(os.path.join(output_path, "__init__.py"), "w") as f:
        f.write("")

# --- HELPER: GENERATE TRACES ---
def generate_trace_events(agent_def, scenarios, count=100):
    events = []
    base_time = datetime.now() - timedelta(days=1)
    
    for i in range(count):
        scenario = random.choice(scenarios)
        trace_id = f"tr_{generate_id()[:8]}"
        start_time = base_time + timedelta(minutes=i*15)
        current_time_ms = 0
        
        workflow_input = scenario.get("initial_input", {})
        total_latency = 0
        status = "success"
        
        # Collect atom spans
        atom_spans = []
        
        for step in scenario["steps"]:
            atom_id = step["atom_id"]
            atom_def = next((a for a in agent_def["atoms"] if a["id"] == atom_id), None)
            
            latency = step.get("latency_ms", random.randint(100, 2000))
            
            atom_span = {
                "timestamp": get_iso_time(start_time, current_time_ms + latency), # End time
                "trace_id": trace_id,
                "agent_id": agent_def["agent_id"],
                "span_type": "atom",
                "span_name": atom_id,
                "atom_type": atom_def["type"] if atom_def else "unknown",
                "input": json.dumps(step["input"]),
                "output": json.dumps(step["output"]),
                "latency_ms": latency,
                "status": "success",
                "tokens_prompt": step.get("tokens", {}).get("prompt", 0),
                "tokens_completion": step.get("tokens", {}).get("completion", 0),
                "cost_usd": step.get("cost_usd", 0.0)
            }
            
            if step.get("error"):
                atom_span["status"] = "error"
                atom_span["error"] = step["error"]
                status = "error"
                atom_spans.append(atom_span)
                total_latency += latency
                current_time_ms += latency
                break
            
            atom_spans.append(atom_span)
            total_latency += latency
            current_time_ms += latency + 5 # Gap

        # Workflow Span
        workflow_span = {
            "timestamp": get_iso_time(start_time, current_time_ms),
            "trace_id": trace_id,
            "agent_id": agent_def["agent_id"],
            "span_type": "workflow",
            "span_name": agent_def["name"],
            "atom_type": "workflow",
            "input": json.dumps(workflow_input),
            "output": json.dumps(atom_spans[-1]["output"]) if atom_spans else "{}",
            "latency_ms": total_latency,
            "status": status,
            "tokens_prompt": sum(s["tokens_prompt"] for s in atom_spans),
            "tokens_completion": sum(s["tokens_completion"] for s in atom_spans),
            "cost_usd": sum(s["cost_usd"] for s in atom_spans)
        }
        
        events.extend(atom_spans)
        events.append(workflow_span)
        
    return events

# ==========================================
# USE CASE 1: L1 Support Triage (RAG)
# ==========================================
agent_1 = {
    "agent_id": "support_triage_01",
    "name": "Customer Support Triage & RAG",
    "atoms": [
        {
            "id": "intent_classifier",
            "type": "llm",
            "model": "gpt-4-turbo",
            "configuration": {
                "temperature": 0.1,
                "top_p": 0.95,
                "max_tokens": 50,
                "stream": False
            },
            "prompts": {
                "system": "You are a helpful customer support assistant...",
                "user": "Classify the intent for: {ticket}",
                "parameters": ["ticket"]
            }
        },
        {
            "id": "kb_retrieval",
            "type": "tool",
            "tool_name": "pinecone_search",
            "configuration": {
                "top_k": 3,
                "metric": "cosine_similarity"
            },
            "prompts": {
                "system": "N/A",
                "user": "Search: {query}",
                "parameters": ["query"]
            }
        },
        {
            "id": "response_drafter",
            "type": "llm",
            "model": "gpt-4-turbo",
            "configuration": {
                "temperature": 0.7,
                "max_tokens": 500
            },
            "prompts": {
                "system": "Draft response...",
                "user": "Context: {context}, Query: {user_query}",
                "parameters": ["context", "user_query"]
            }
        }
    ],
    "flow": [
        {"from": "__start__", "to": "intent_classifier"},
        {"from": "intent_classifier", "to": "kb_retrieval", "condition": "intent == 'technical'"},
        {"from": "kb_retrieval", "to": "response_drafter"},
        {"from": "response_drafter", "to": "__end__"}
    ]
}

scenarios_1 = [
    {
        "initial_input": {"ticket": "How do I reset my API key?"},
        "steps": [
            {
                "atom_id": "intent_classifier",
                "input": {"ticket": "How do I reset my API key?"},
                "output": {"intent": "technical", "confidence": 0.99},
                "latency_ms": 450,
                "tokens": {"prompt": 120, "completion": 5}
            },
            {
                "atom_id": "kb_retrieval",
                "input": {"query": "reset API key"},
                "output": {"chunks": ["Settings > Security > Generate Key"]},
                "latency_ms": 150
            },
            {
                "atom_id": "response_drafter",
                "input": {"context": "Settings > Security...", "user_query": "How do I reset..."},
                "output": "Go to Settings > Security and click Generate Key.",
                "latency_ms": 2100,
                "tokens": {"prompt": 400, "completion": 40},
                "cost_usd": 0.012
            }
        ]
    },
    {
        "initial_input": {"ticket": "My bill is wrong."},
        "steps": [
            {
                "atom_id": "intent_classifier",
                "input": {"ticket": "My bill is wrong."},
                "output": {"intent": "billing", "confidence": 0.95},
                "latency_ms": 500,
                "tokens": {"prompt": 110, "completion": 5}
            }
        ]
    }
]

# ==========================================
# USE CASE 2: Financial Invoice Extraction
# ==========================================
agent_2 = {
    "agent_id": "finance_extractor_02",
    "name": "Invoice Structured Data Extraction",
    "atoms": [
        {
            "id": "ocr_parse",
            "type": "tool",
            "tool_name": "textract",
            "configuration": {"confidence_threshold": 0.8},
            "prompts": {"system": "N/A", "user": "File: {file_url}", "parameters": ["file_url"]}
        },
        {
            "id": "entity_extractor",
            "type": "llm",
            "model": "claude-3-opus",
            "configuration": {"temperature": 0.0},
            "prompts": {"system": "Extract JSON...", "user": "Text: {text}", "parameters": ["text"]}
        },
        {
            "id": "math_validator",
            "type": "code_execution",
            "lang": "python",
            "configuration": {"timeout_ms": 200},
            "prompts": {"system": "N/A", "user": "Validate: {json}", "parameters": ["json"]}
        }
    ],
    "flow": [
        {"from": "__start__", "to": "ocr_parse"},
        {"from": "ocr_parse", "to": "entity_extractor"},
        {"from": "entity_extractor", "to": "math_validator"},
        {"from": "math_validator", "to": "__end__"}
    ]
}

scenarios_2 = [
    {
        "initial_input": {"file_url": "s3://invoices/inv_001.pdf"},
        "steps": [
            {
                "atom_id": "ocr_parse",
                "input": {"file_url": "s3://invoices/inv_001.pdf"},
                "output": {"raw_text": "Item A $50\nItem B $20\nTotal $70"},
                "latency_ms": 1200
            },
            {
                "atom_id": "entity_extractor",
                "input": {"text": "Item A $50..."},
                "output": {"items": [{"name": "Item A", "price": 50}, {"name": "Item B", "price": 20}], "total": 70},
                "latency_ms": 4500,
                "tokens": {"prompt": 800, "completion": 120},
                "cost_usd": 0.03
            },
            {
                "atom_id": "math_validator",
                "input": {"json": "..."},
                "output": {"valid": True},
                "latency_ms": 15
            }
        ]
    }
]

# ==========================================
# USE CASE 3: SDR Outreach Generator
# ==========================================
agent_3 = {
    "agent_id": "sdr_outreach_03",
    "name": "LinkedIn Personalized Outreach",
    "atoms": [
        {
            "id": "profile_summarizer",
            "type": "llm",
            "model": "gpt-3.5-turbo",
            "configuration": {"temperature": 0.3},
            "prompts": {"system": "Summarize...", "user": "Profile: {dump}", "parameters": ["dump"]}
        },
        {
            "id": "company_researcher",
            "type": "tool",
            "tool_name": "tavily_search",
            "configuration": {"max_results": 3},
            "prompts": {"system": "N/A", "user": "Company: {company}", "parameters": ["company"]}
        },
        {
            "id": "hook_generator",
            "type": "llm",
            "model": "gpt-4",
            "configuration": {"temperature": 0.8},
            "prompts": {"system": "Write hook...", "user": "Summary: {summary}, News: {news}", "parameters": ["summary", "news"]}
        }
    ],
    "flow": [
        {"from": "__start__", "to": "profile_summarizer"},
        {"from": "profile_summarizer", "to": "company_researcher"},
        {"from": "company_researcher", "to": "hook_generator"},
        {"from": "hook_generator", "to": "__end__"}
    ]
}

scenarios_3 = [
    {
        "initial_input": {"linkedin_url": "linkedin.com/in/jane-doe"},
        "steps": [
            {
                "atom_id": "profile_summarizer",
                "input": {"linkedin_dump": "Jane Doe, VP Engineering..."},
                "output": "VP Eng, Scaling Teams",
                "latency_ms": 900,
                "tokens": {"prompt": 600, "completion": 30}
            },
            {
                "atom_id": "company_researcher",
                "input": {"company": "TechFirm"},
                "output": "Launched new API product.",
                "latency_ms": 2500
            },
            {
                "atom_id": "hook_generator",
                "input": {"summary": "VP Eng", "news": "New API"},
                "output": "Hi Jane, loved the new API launch! As a VP of Eng...",
                "latency_ms": 3200,
                "tokens": {"prompt": 1500, "completion": 80},
                "cost_usd": 0.04
            }
        ]
    }
]

# ==========================================
# USE CASE 4: Python Code Security Reviewer
# ==========================================
agent_4 = {
    "agent_id": "code_sec_04",
    "name": "Python Security Auditor",
    "atoms": [
        {
            "id": "ast_parser",
            "type": "code",
            "lang": "python",
            "configuration": {"version": "3.9"},
            "prompts": {"system": "N/A", "user": "Code: {code}", "parameters": ["code"]}
        },
        {
            "id": "vuln_scanner",
            "type": "llm",
            "model": "gpt-4-32k",
            "configuration": {"temperature": 0.0},
            "prompts": {"system": "Find vulns...", "user": "AST: {ast}", "parameters": ["ast"]}
        },
        {
            "id": "fix_suggester",
            "type": "llm",
            "model": "gpt-4",
            "configuration": {"temperature": 0.2},
            "prompts": {"system": "Suggest fix...", "user": "Vuln: {vuln}", "parameters": ["vuln"]}
        }
    ],
    "flow": [
        {"from": "__start__", "to": "ast_parser"},
        {"from": "ast_parser", "to": "vuln_scanner"},
        {"from": "vuln_scanner", "to": "fix_suggester", "condition": "vulnerabilities_found > 0"},
        {"from": "fix_suggester", "to": "__end__"}
    ]
}

scenarios_4 = [
    {
        "initial_input": {"code_snippet": "eval(user_input)"},
        "steps": [
            {
                "atom_id": "ast_parser",
                "input": {"code": "eval(user_input)"},
                "output": {"ast": "Call(func=Name(id='eval')...)"},
                "latency_ms": 40
            },
            {
                "atom_id": "vuln_scanner",
                "input": {"ast": "Call...", "code": "eval..."},
                "output": {"vulnerabilities": ["Arbitrary Code Execution"]},
                "latency_ms": 5000,
                "tokens": {"prompt": 2000, "completion": 20}
            },
            {
                "atom_id": "fix_suggester",
                "input": {"vuln": "Arbitrary Code Execution"},
                "output": "Avoid eval(). Use ast.literal_eval() if safe.",
                "latency_ms": 3500,
                "tokens": {"prompt": 2100, "completion": 50}
            }
        ]
    }
]

# ==========================================
# USE CASE 5: Healthcare Appointment Scheduler
# ==========================================
agent_5 = {
    "agent_id": "health_schedule_05",
    "name": "Dr. Smith Scheduler Bot",
    "atoms": [
        {
            "id": "slot_check",
            "type": "tool",
            "tool_name": "calendar_api",
            "configuration": {"lookahead_days": 14},
            "prompts": {"system": "N/A", "user": "Date: {date}", "parameters": ["date"]}
        },
        {
            "id": "negotiator",
            "type": "llm",
            "model": "gpt-3.5-turbo-0613",
            "configuration": {"temperature": 0.7},
            "prompts": {"system": "Negotiate...", "user": "Slots: {slots}", "parameters": ["slots"]}
        },
        {
            "id": "confirmation",
            "type": "llm",
            "model": "gpt-3.5-turbo",
            "configuration": {"temperature": 0.0},
            "prompts": {"system": "Confirm...", "user": "Response: {user_response}", "parameters": ["user_response"]}
        }
    ],
    "flow": [
        {"from": "__start__", "to": "slot_check"},
        {"from": "slot_check", "to": "negotiator"},
        {"from": "negotiator", "to": "confirmation", "condition": "user_agrees"},
        {"from": "confirmation", "to": "__end__"}
    ]
}

scenarios_5 = [
    {
        "initial_input": {"intent": "Book appointment"},
        "steps": [
            {
                "atom_id": "slot_check",
                "input": {"date": "2023-11-01"},
                "output": {"available": ["09:00", "15:00"]},
                "latency_ms": 300
            },
            {
                "atom_id": "negotiator",
                "input": {"slots": ["09:00", "15:00"]},
                "output": "We have 9am or 3pm.",
                "latency_ms": 800,
                "tokens": {"prompt": 200, "completion": 15}
            },
            {
                "atom_id": "confirmation",
                "input": {"user_response": "3pm is good."},
                "output": "Booked 3pm.",
                "latency_ms": 400,
                "tokens": {"prompt": 250, "completion": 10}
            }
        ]
    }
]

# Generate Datasets
datasets = [
    (agent_1, scenarios_1),
    (agent_2, scenarios_2),
    (agent_3, scenarios_3),
    (agent_4, scenarios_4),
    (agent_5, scenarios_5)
]

# Define CSV columns
fieldnames = [
    "timestamp", "trace_id", "agent_id", "span_type", "span_name", 
    "atom_type", "input", "output", "latency_ms", "status", 
    "tokens_prompt", "tokens_completion", "cost_usd", "error"
]

for i, (agent, scenarios) in enumerate(datasets):
    project_id = i + 1
    agent_name = agent["agent_id"] # Use agent_id as the folder name
    
    # 1. Structure: {project_id}/{agent_name}/baseline/wyr_runtime/
    runtime_path = f"{base_output_dir}/{project_id}/{agent_name}/baseline/wyr_runtime"
    generate_agent_code(agent, project_id, runtime_path)
    
    # 2. Structure: {project_id}/{agent_name}/traces/
    traces_path = f"{base_output_dir}/{project_id}/{agent_name}/traces"
    os.makedirs(traces_path, exist_ok=True)
    
    # Generate and Save Traces (CSV)
    trace_events = generate_trace_events(agent, scenarios, count=100)
    
    csv_filename = f"{traces_path}/traces.csv"
    with open(csv_filename, "w", newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(trace_events)

print(f"Successfully generated structured agent data in '{base_output_dir}/'")
