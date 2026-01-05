# Vespa Shopify - Minimal Vespa app for product search

VESPA_APP_DIR := src/main/application
DOCKER_CONTAINER := vespa-shopify
VERTEX_CATALOG := /Users/jonathanthomson/shopify-sync/data/vertex-ai/retail_catalog_with_rooms.jsonl
VESPA_FEED_FILE := /tmp/vespa-shopify-feed.jsonl

# AWS Configuration
AWS_PKI_DIR := /Users/jonathanthomson/fy-core/lib/vespa-app/aws/pki
AWS_TLS_KEY := $(AWS_PKI_DIR)/client/client.key
AWS_TLS_CERT := $(AWS_PKI_DIR)/client/client.pem
AWS_TLS_CA := $(AWS_PKI_DIR)/vespa/ca-vespa.pem

.PHONY: help docker-start docker-stop docker-clean deploy-local deploy-aws package-local package-aws convert feed feed-aws query test

help:
	@echo "Vespa Shopify - Product Search Application"
	@echo ""
	@echo "Local Development:"
	@echo "  make docker-start    - Start local Vespa container"
	@echo "  make docker-stop     - Stop local Vespa container"
	@echo "  make docker-clean    - Remove local Vespa container and data"
	@echo "  make deploy-local    - Deploy application to local Vespa"
	@echo "  make feed            - Feed products to local Vespa"
	@echo ""
	@echo "AWS Production:"
	@echo "  make deploy-aws      - Deploy application to AWS EKS cluster"
	@echo "  make feed-aws        - Feed products to AWS cluster"
	@echo ""
	@echo "Data Management:"
	@echo "  make convert         - Convert full Vertex AI catalog to Vespa format"
	@echo "  make convert-sample  - Convert 1000 products (for testing)"
	@echo ""
	@echo "Testing:"
	@echo "  make query           - Run sample queries on local"
	@echo "  make query-aws       - Run sample queries on AWS"

# === Application Packaging ===

package-local:
	@echo "Creating local application package..."
	@rm -rf /tmp/vespa-app-local
	@mkdir -p /tmp/vespa-app-local
	@cp -r $(VESPA_APP_DIR)/schemas /tmp/vespa-app-local/
	@cp -r $(VESPA_APP_DIR)/search /tmp/vespa-app-local/ 2>/dev/null || true
	@cp $(VESPA_APP_DIR)/environments/local/hosts.xml /tmp/vespa-app-local/
	@cp $(VESPA_APP_DIR)/environments/local/services.xml /tmp/vespa-app-local/
	@cd /tmp/vespa-app-local && zip -r /tmp/vespa-shopify-local.zip .
	@echo "Package created: /tmp/vespa-shopify-local.zip"

package-aws:
	@echo "Creating AWS application package..."
	@rm -rf /tmp/vespa-app-aws
	@mkdir -p /tmp/vespa-app-aws
	@cp -r $(VESPA_APP_DIR)/schemas /tmp/vespa-app-aws/
	@cp -r $(VESPA_APP_DIR)/search /tmp/vespa-app-aws/ 2>/dev/null || true
	@cp $(VESPA_APP_DIR)/environments/aws/hosts.xml /tmp/vespa-app-aws/
	@cp $(VESPA_APP_DIR)/environments/aws/services.xml /tmp/vespa-app-aws/
	@cp $(VESPA_APP_DIR)/validation-overrides.xml /tmp/vespa-app-aws/ 2>/dev/null || true
	@cd /tmp/vespa-app-aws && zip -r /tmp/vespa-shopify-aws.zip .
	@echo "Package created: /tmp/vespa-shopify-aws.zip"

# === Local Docker Development ===

docker-start:
	@echo "Starting Vespa container..."
	docker run --detach --name $(DOCKER_CONTAINER) \
		--hostname vespa-shopify \
		--publish 8090:8080 \
		--publish 19072:19071 \
		vespaengine/vespa:8
	@echo "Waiting for config server..."
	@until docker exec $(DOCKER_CONTAINER) curl -s http://localhost:19071/state/v1/health 2>/dev/null | grep -q '"UP"'; do \
		sleep 2; \
		echo "  Waiting..."; \
	done
	@echo "Vespa container ready!"

docker-stop:
	docker stop $(DOCKER_CONTAINER) || true

docker-clean: docker-stop
	docker rm $(DOCKER_CONTAINER) || true

deploy-local: package-local
	@echo "Deploying application to local Vespa..."
	vespa deploy /tmp/vespa-app-local --target http://localhost:19072 --wait 120
	@echo "Application deployed!"

# === AWS EKS Production ===

deploy-aws: package-aws
	@echo "Deploying application to AWS EKS..."
	@echo "Note: Ensure kubectl port-forward vespa-0 19071:19071 is running"
	curl --key $(AWS_TLS_KEY) --cert $(AWS_TLS_CERT) --cacert $(AWS_TLS_CA) \
		--header "Content-Type:application/zip" \
		--data-binary @/tmp/vespa-shopify-aws.zip \
		"https://localhost:19071/application/v2/tenant/default/prepareandactivate"
	@echo ""
	@echo "Application deployed to AWS!"

feed-aws:
	@echo "Feeding products to AWS cluster..."
	@echo "Note: Ensure kubectl port-forward vespa-0 8080:8080 is running"
	VESPA_CLI_DATA_PLANE_KEY_FILE=$(AWS_TLS_KEY) \
	VESPA_CLI_DATA_PLANE_CERT_FILE=$(AWS_TLS_CERT) \
	VESPA_CLI_DATA_PLANE_CA_CERT_FILE=$(AWS_TLS_CA) \
	vespa feed $(VESPA_FEED_FILE) --target https://localhost:8080
	@echo "Feed complete!"

query-aws:
	@echo "Running queries on AWS..."
	curl -s --key $(AWS_TLS_KEY) --cert $(AWS_TLS_CERT) --cacert $(AWS_TLS_CA) \
		"https://localhost:8080/search/?yql=select%20*%20from%20product%20where%20true%20limit%205"

# === Data Management ===

convert:
	@echo "Converting Vertex AI catalog to Vespa format..."
	python3 scripts/convert-vertex-to-vespa.py \
		--input $(VERTEX_CATALOG) \
		--output $(VESPA_FEED_FILE) \
		--primary-only
	@echo "Conversion complete: $(VESPA_FEED_FILE)"

convert-sample:
	@echo "Converting sample (1000 products)..."
	python3 scripts/convert-vertex-to-vespa.py \
		--input $(VERTEX_CATALOG) \
		--output $(VESPA_FEED_FILE) \
		--primary-only \
		--limit 1000

feed:
	@echo "Feeding products to local Vespa..."
	vespa feed $(VESPA_FEED_FILE) --target http://localhost:8090
	@echo "Feed complete!"

convert-feed: convert feed

convert-feed-sample: convert-sample feed

# === Testing ===

query:
	@echo "Running sample queries..."
	@echo ""
	@echo "=== All products (first 5) ==="
	vespa query 'yql=select * from product where true limit 5' --target http://localhost:8090
	@echo ""
	@echo "=== Category: Nature ==="
	vespa query 'yql=select * from product where category_paths contains "Nature" limit 5' --target http://localhost:8090

query-filter:
	@echo "Query with filters..."
	vespa query 'yql=select * from product where category_paths contains "Nature" and orientation = "portrait" limit 5' --target http://localhost:8090

query-facets:
	@echo "Query with facet counts..."
	vespa query 'yql=select * from product where true limit 0' \
		'select=all(group(orientation) each(output(count())))' \
		--target http://localhost:8090

test: query
	@echo ""
	@echo "Basic tests passed!"
