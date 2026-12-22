import os
from pprint import pprint
import argparse
import hashlib
import json
import logging
import shelve
from pathlib import Path

import library.embedding as embedding
from library import prompt_templates
from library.ai import ai_ask
from library.config_loader import load_config
from library.db.engine import get_session
from library.document_repository import DocumentRepository
from library.text_detect_language import text_language_detect

cfg = load_config()
logging.basicConfig(level=logging.INFO)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Accepts a question from CLI")
    parser.add_argument('--minimal_similarity', type=float, default="0.30",
                        help="Set minimal similarity threshold", required=False)
    parser.add_argument('--question', type=str, help="Enter your question", required=False)
    parser.add_argument("-query", help="Specify the question to ask LLM")
    parser.add_argument("-model", help="model to query", default="amazon.titan-tg1-large")
    # parser.add_argument("-model", help="model to query", default="gpt-4")
    parser.add_argument("-nc", action="store_true", help="Never use cache")
    parser.add_argument("-en", action="store_true", help="The text string is in English")
    parser.add_argument("-pl", action="store_true", help="The text string is in Polish (default language)")

    args = parser.parse_args()
    llm_model = args.model
    language_default = "pl"
    # use_cache = os.getenv("USE_CACHE")
    use_cache = False
    answer = True
    use_own_knowledge = True
    model_embedding = "amazon.titan-embed-text-v1"
    # model = "text-embedding-ada-002"
    knowledge_database_txt = ""
    similar_results = None

    dependencies = {}
    if args.question:
        question = args.question
    else:
        # question = "jakie narzędzia wspomagają pracę z Kubernetesem?"
        # question = "Kubernetes i security"
        # question = "Jak zrobić animację 3D w przeglądarce?"
        # question = "Jakie narzędzia wspomagają pracę w konsoli linuksowej?"
        default_question = prompt_templates.resolve_document_analysis_prompt("legacy_rag_question")
        question = default_question.user
        dependencies["legacy_rag_question"] = default_question.label
        # question = "Czy są egzaminy z języka Python?"
        # question = "mapa trendów"
        # question = "Wymień osoby zajmujące się geopolityką"
        # question = "Jakie zakłady produkują rakiety przeciwlotnicze w Rosji"
        # question = "Jakich dronów używa polska armia?"
        # question = "Jaki system radarowy atakują ukraincy w rosji?"
        # question = "Czym jest SLO w pracy DevOps-a?"
        # question = "Co to jest deepfake?"
        # question = "Jak Rosja straszy sąsiadów?"
        # question = "What is the best way to validate if python flask application is alive on AWS Fragate? I'm using ECS service and want to define Healthcheck"

    language = language_default
    if args.nc:
        use_cache = False
        os.environ['USE_CACHE'] = 'False'

    if args.en:
        logging.info("Your text is supposed to be in English.")
        language = "en"
    elif args.pl:
        logging.info("Your text is supposed to be in Polish")
        language = "pl"
    else:
        logging.info("No language selection made, checking using AWS service")
        language = text_language_detect(text=question)

    logging.info(f"Language: {language}")
    query = question

    if use_own_knowledge:
        question_embedding = embedding.get_embedding(model=model_embedding, text=query)

        if question_embedding.status == "error" or question_embedding.embedding is None:
            logging.error("question embedding not found (None), please check your input")
            exit(1)

        # pprint(question_embedding)
        with get_session() as session:
            similar_results = DocumentRepository(session).get_similar(
                model=model_embedding, embedding=question_embedding.embedding, limit=30,
                minimal_similarity=args.minimal_similarity,
            )

        logging.info(f"Minimal similarity: {args.minimal_similarity}")

        embedding_text_length = 0
        if similar_results is None:
            logging.error("Similar results not found (None), looks like embedding service is not available")
            exit(1)

        websites_in_result = []
        for result in similar_results:
            embedding_text_length += result['embeddings_text_length']
            if result['document_id'] not in websites_in_result:
                websites_in_result.append(result['document_id'])
            print(f"{result['document_id']} {result['id']} {result['similarity']} {result['url']}")
            print(result["title"])
            source_text = result["text_original"] or result["text"]
            print(source_text)
            knowledge_database_txt += "\n---\n" + source_text

            print("\n")
        print("\nSummary:")
        print(f"Length of embedded text: {embedding_text_length}")
        print(f"Websites in DB with those embeddings: {len(websites_in_result)}")
        pprint(websites_in_result.sort())

        print(f"Created local database for this query (len: {len(knowledge_database_txt)} characters):")
        print(knowledge_database_txt)

    if answer:
        if use_own_knowledge:
            prompt = prompt_templates.resolve_document_analysis_prompt(
                "legacy_rag_context", query=query, knowledge_database_txt=knowledge_database_txt,
            )
        else:
            prompt = prompt_templates.resolve_document_analysis_prompt("legacy_rag_direct", query=query)

        titan = None
        if use_cache:
            if llm_model in ("amazon.titan-tg1-large", "aws"):
                titan = prompt_templates.resolve_document_analysis_prompt("bedrock_titan_wrapper", query=prompt.user)
                dependencies["bedrock_titan_wrapper"] = titan.label
            key_input = [llm_model, prompt.label, dependencies, titan.user if titan else prompt.user]
            key = hashlib.sha256(json.dumps(key_input, sort_keys=True).encode("utf-8")).hexdigest()
            cache_path = Path("tmp/embeddings_search_cache")
            cache_path.parent.mkdir(exist_ok=True)
            with shelve.open(str(cache_path)) as cache:
                cached = cache.get(key)
            if cached:
                logging.info("Entry found in cache (%s)", cached["prompt_version"])
                print(cached["answer"])
                exit(0)

        logging.debug(f"Will ask {llm_model} query: {prompt.user}")
        print(f"Query: {prompt.user}")
        response = ai_ask(
            query=prompt.user, model=llm_model, prompt_version=prompt.label,
            prompt_dependencies=dependencies, bedrock_titan_prompt=titan,
        )
        pprint(response.response_text)

        if use_cache:
            with shelve.open(str(cache_path)) as cache:
                cache[key] = {"answer": response.response_text, "prompt_version": prompt.label,
                              "prompt_dependencies": dependencies}

        if use_own_knowledge:
            print("\nSources:")
            sources_printed = []
            i = 1
            for source in similar_results:
                if source["document_id"] not in sources_printed:
                    sources_printed.append(source["document_id"])
                    print(i, source['document_type'], source["document_id"], source['title'] + " " + source["url"])
                    i += 1
