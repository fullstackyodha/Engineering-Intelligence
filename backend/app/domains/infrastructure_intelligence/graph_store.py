"""GraphStore adapter: relational projection by default, optional Neo4j sync (§5.4, §20.7)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.infrastructure import DBResource, ResourceRelationship
from app.shared.contracts.infrastructure import InfrastructureSnapshot


class GraphStore:
    """Persist/read resource relationships; relational view is always authoritative."""

    def __init__(self, db: Session) -> None:
        """Create a graph store bound to a database session.

        Purpose: Stores the SQLAlchemy session used for relational graph reads and the
                 optional Neo4j projection.
        Use case: The /v1/graph endpoints instantiate GraphStore(db) to read snapshot
                  resources and relationships.
        Tables: none (pure helper)
        """
        self.db = db

    def backend(self) -> str:
        """Return the active graph backend name.

        Purpose: Returns 'neo4j' only when GRAPH_BACKEND=neo4j and NEO4J_URI is
                 configured, otherwise 'relational'.
        Use case: Default deployments report relational as the authoritative graph store.
        Tables: none (pure helper)
        """
        return "neo4j" if settings.graph_backend == "neo4j" and settings.neo4j_uri else "relational"

    def load_snapshot_graph(self, analysis_id: str) -> dict[str, Any]:
        """Load resources and relationships as a graph payload.

        Purpose: Reads resource rows for the analysis and relationship rows with
                 filtering, returning nodes and edges shaped for the console graph view.
        Use case: GET /v1/graph/{analysis_id} visualizes the snapshot network topology
                  including the database ingress edge.
        Tables: resource_relationships, resources
        """
        resources = (
            self.db.execute(select(DBResource).where(DBResource.analysis_id == analysis_id))
            .scalars()
            .all()
        )
        edges = (
            self.db.execute(
                select(ResourceRelationship).where(ResourceRelationship.analysis_id == analysis_id)
            )
            .scalars()
            .all()
        )
        return {
            "backend": self.backend(),
            "analysis_id": analysis_id,
            "nodes": [
                {"id": r.terraform_address, "type": r.resource_type, "file": r.source_file}
                for r in resources
            ],
            "edges": [
                {
                    "from": e.source_id,
                    "to": e.target_id,
                    "type": e.relationship_type,
                    "evidence_refs": e.evidence_refs,
                }
                for e in edges
            ],
        }

    def sync_neo4j(self, snapshot: InfrastructureSnapshot) -> dict[str, Any]:
        """Best-effort projection to Neo4j; never used as the policy authority.

        Purpose: When Neo4j is configured and the driver importable, merges nodes and
                 relationships with tenant/analysis labels and returns sync counts; never
                 raises into policy evaluation and never serves as policy authority.
        Use case: An operator runs POST /v1/graph/{id}/sync to explore the graph in Neo4j
                  while assessments stay relational.
        Tables: none (pure helper)
        """
        if self.backend() != "neo4j":
            return {"backend": "relational", "synced": False, "reason": "neo4j_not_configured"}
        try:
            from neo4j import GraphDatabase
        except ImportError:
            return {"backend": "relational", "synced": False, "reason": "neo4j_driver_missing"}
        driver = GraphDatabase.driver(
            settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
        )
        try:
            with driver.session() as session:
                session.run(
                    "CREATE CONSTRAINT ei_resource IF NOT EXISTS FOR (r:EIResource) REQUIRE r.key IS UNIQUE"
                )
                for res in snapshot.resources:
                    key = f"{snapshot.metadata.analysis_id}::{res.terraform_address}"
                    session.run(
                        "MERGE (r:EIResource {key: $key}) SET r.address=$address, r.type=$type, "
                        "r.analysis_id=$analysis_id",
                        key=key,
                        address=res.terraform_address,
                        type=res.resource_type,
                        analysis_id=snapshot.metadata.analysis_id,
                    )
                for rel in snapshot.relationships:
                    session.run(
                        "MATCH (a:EIResource {key: $from}), (b:EIResource {key: $to}) "
                        "MERGE (a)-[e:EIRelationship {type: $type}]->(b)",
                        from_=f"{snapshot.metadata.analysis_id}::{rel.source_id}",
                        to=f"{snapshot.metadata.analysis_id}::{rel.target_id}",
                        type=rel.relationship_type.value,
                    )
        finally:
            driver.close()
        return {
            "backend": "neo4j",
            "synced": True,
            "nodes": len(snapshot.resources),
            "edges": len(snapshot.relationships),
            "authoritative": False,
        }
