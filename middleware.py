import spacy
import re

# Load the lightweight model to maintain low latency
nlp = spacy.load("en_core_web_sm")

def extract_linguistic_exclusions(prompt_text):
    """
    Parses natural language prompts to mathematically extract exclusion targets.
    Handles both active verbs ('exclude X') and prepositional negation ('everything but X').
    """
    doc = nlp(prompt_text)
    exclusions = []
    
    exclusion_verbs = ["exclude", "ignore", "omit", "skip", "block"]
    exclusion_preps = ["but", "except", "without", "excluding"]
    modifier_tags = ["compound", "nummod", "amod", "nmod"]
    
    for token in doc:
        # Branch 1: Active Verbs
        if token.lemma_.lower() in exclusion_verbs:
            for child in token.children:
                if child.dep_ in ["dobj", "conj"]:
                    exclusions.append(child.text)
                    for sub_child in child.children:
                        if sub_child.dep_ in modifier_tags:
                            exclusions.append(sub_child.text)
        
        # Branch 2: Prepositional Negation
        if token.lemma_.lower() in exclusion_preps and token.dep_ == "prep":
            for child in token.children:
                if child.dep_ == "pobj":
                    exclusions.append(child.text)
                    for sub_child in child.children:
                        if sub_child.dep_ in modifier_tags:
                            exclusions.append(sub_child.text)
                            
    # Normalize extracted strings for strict ChromaDB matching
    return [re.sub(r'[^a-z0-9]', '', e.lower()) for e in exclusions]

if __name__ == "__main__":
    # Run this file directly to test the NLP logic in isolation
    tests = [
        "Find high severity tickets, but exclude kvcache.",
        "Show me database lockups, without 503 error codes.",
        "Get all tickets except the apigateway component."
    ]
    for text in tests:
        print(f"Query: {text}\nTargets Blocked: {extract_linguistic_exclusions(text)}\n")