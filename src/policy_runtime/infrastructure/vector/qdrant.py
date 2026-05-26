class QdrantClientAdapter:
    def collection_names(self) -> list[str]:
        return ["policy_events", "articles", "memories"]
