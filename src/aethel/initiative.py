from __future__ import annotations

import hashlib
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from aethel.curiosity import CuriosityLedger
from aethel.domain import GoalOrigin
from aethel.evolution import EvolutionEngine
from aethel.personality import PersonalityEngine
from aethel.planner import GoalPlanner
from aethel.storage import Storage


class InitiativeError(RuntimeError):
    pass


class InitiativeEngine:
    """Persistent, evidence-labelled initiative ranking and safe project planning."""

    SCAN_INTERVAL_HOURS = 6
    DAILY_SUGGESTION_LIMIT = 5
    DAILY_AUTOSTART_LIMIT = 1
    AUTOSTART_THRESHOLD = 0.70
    STOP_WORDS = {
        "a", "à", "ao", "aos", "as", "com", "como", "da", "das", "de", "do", "dos",
        "e", "em", "entre", "essa", "esse", "esta", "este", "eu", "foi", "for", "from",
        "how", "in", "is", "it", "me", "my", "na", "nas", "no", "nos", "o", "of", "on",
        "or", "os", "para", "pela", "pelo", "por", "que", "sua", "the", "um", "uma", "what",
        "when", "where", "which", "who", "why", "with", "you", "your",
    }

    # These are Aethel's explicit system priorities, not claims of human feelings.
    SYSTEM_INTERESTS = (
        ("memória e continuidade", 0.45),
        ("autonomia confiável", 0.40),
        ("percepção local segura", 0.35),
        ("evolução reversível", 0.40),
    )

    def __init__(
        self,
        storage: Storage,
        agent_id: str,
        planner: GoalPlanner,
        curiosity: CuriosityLedger,
        evolution: EvolutionEngine,
        provider_name: str = "offline",
        personality: PersonalityEngine | None = None,
    ) -> None:
        self.storage = storage
        self.agent_id = agent_id
        self.planner = planner
        self.curiosity = curiosity
        self.evolution = evolution
        self.provider_name = provider_name
        self.personality = personality or PersonalityEngine(storage, agent_id)
        self._tick_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._seed_system_interests()

    def _events(self, limit: int = 1000) -> list[dict[str, Any]]:
        return self.storage.list_events(self.agent_id, limit)

    @staticmethod
    def _words(text: str) -> set[str]:
        words = {word.casefold() for word in re.findall(r"[\wÀ-ÿ]+", text) if len(word) > 2}
        return words - InitiativeEngine.STOP_WORDS

    @classmethod
    def _similarity(cls, left: str, right: str) -> float:
        a, b = cls._words(left), cls._words(right)
        if not a or not b:
            return 0.0
        return len(a & b) / max(1, min(len(a), len(b)))

    def _current_interests(self) -> list[dict[str, Any]]:
        latest: dict[str, dict[str, Any]] = {}
        for event in self._events(1000):
            if event["event_type"] == "initiative.interest_saved":
                latest.setdefault(event["payload"].get("interest_id", ""), event["payload"])
        return [item for item in latest.values() if item.get("active", True)]

    def _seed_system_interests(self) -> None:
        existing = {item.get("label", "").casefold() for item in self._current_interests()}
        for label, weight in self.SYSTEM_INTERESTS:
            if label.casefold() in existing:
                continue
            self.storage.append_event(
                self.agent_id,
                "initiative.interest_saved",
                {
                    "interest_id": str(uuid4()),
                    "label": label,
                    "rationale": "Aethel system priority derived from its architecture and persistent identity.",
                    "weight": weight,
                    "origin": "system_priority",
                    "classification": "configured_priority",
                    "active": True,
                },
            )

    def add_interest(self, label: str, rationale: str = "", weight: float = 0.7) -> dict[str, Any]:
        text = " ".join(label.split())[:120]
        if not text:
            raise ValueError("interest label is required")
        if not 0.0 <= float(weight) <= 1.0:
            raise ValueError("interest weight must be between 0 and 1")
        previous = next(
            (item for item in self._current_interests() if item.get("label", "").casefold() == text.casefold()),
            None,
        )
        interest_id = previous["interest_id"] if previous else str(uuid4())
        payload = {
            "interest_id": interest_id,
            "label": text,
            "rationale": " ".join(rationale.split())[:500],
            "weight": round(float(weight), 3),
            "origin": "explicit_user_interest",
            "classification": "explicit_interest",
            "active": True,
        }
        event_id = self.storage.append_event(self.agent_id, "initiative.interest_saved", payload)
        return {**payload, "event_id": event_id}

    def _derive_preference_interests(self) -> int:
        memories = [
            item for item in self.storage.list_memories(self.agent_id, 300)
            if item["assertion_kind"] == "preference" and item["valid_to"] is None
        ]
        current = self._current_interests()
        existing_sources = {item.get("source_memory_id") for item in current if item.get("source_memory_id")}
        active_memory_ids = {item["memory_id"] for item in memories}
        created = 0
        for memory in memories:
            if memory["memory_id"] in existing_sources:
                continue
            label = f"{memory['subject']}: {memory['value']}"[:120]
            payload = {
                "interest_id": str(uuid4()),
                "label": label,
                "rationale": "Alignment cue derived from an explicit preference; it is not permission to act externally.",
                "weight": round(min(0.6, float(memory["confidence"]) * 0.6), 3),
                "origin": "memory_preference",
                "classification": "hypothesis",
                "source_memory_id": memory["memory_id"],
                "active": True,
            }
            self.storage.append_event(self.agent_id, "initiative.interest_saved", payload)
            created += 1
        for interest in current:
            source_memory_id = interest.get("source_memory_id")
            if source_memory_id and source_memory_id not in active_memory_ids:
                self.storage.append_event(
                    self.agent_id,
                    "initiative.interest_saved",
                    interest | {"active": False, "rationale": "Source preference is no longer active."},
                )
        return created

    def _refresh_recurrent_interests(self, events: list[dict[str, Any]]) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        counts: dict[str, list[str]] = {}
        for event in events:
            if event["event_type"] not in {"evolution.observation", "initiative.signal_recorded"}:
                continue
            try:
                occurred = datetime.fromisoformat(event["occurred_at"])
                if occurred.tzinfo is None:
                    occurred = occurred.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if occurred < cutoff:
                continue
            category = str(event["payload"].get("category", "")).strip().casefold()
            if category:
                counts.setdefault(category, []).append(event["event_id"])
        existing = {item.get("label", "").casefold() for item in self._current_interests()}
        created = 0
        for category, event_ids in counts.items():
            label = f"recurring {category} signals"
            if len(event_ids) < 3 or label.casefold() in existing:
                continue
            self.storage.append_event(
                self.agent_id,
                "initiative.interest_saved",
                {
                    "interest_id": str(uuid4()),
                    "label": label[:120],
                    "rationale": f"This system topic appeared {len(event_ids)} times in recent evidence.",
                    "weight": 0.35,
                    "origin": "recurrent_computational_signal",
                    "classification": "hypothesis",
                    "evidence_event_ids": event_ids[-10:],
                    "active": True,
                },
            )
            existing.add(label.casefold())
            created += 1
        return created

    def personality_profile(self) -> dict[str, Any]:
        identity = self.storage.get_identity(self.agent_id)
        constitution = identity.constitution if identity else ""
        text = constitution.casefold()
        cue_groups = {
            "truthfulness": ("truth", "honest", "uncertainty", "evidence", "verdade", "incerteza"),
            "user_agency": ("agency", "protect", "consent", "choice", "autonomy", "controle"),
            "reversibility": ("reversible", "rollback", "recover", "reversível", "recuperação"),
            "locality": ("local", "privacy", "private", "privacidade"),
            "exploration": ("curiosity", "curious", "investigate", "research", "learn", "investigar", "aprender"),
        }
        constitution_traits = {
            key: round(min(1.0, 0.2 + 0.2 * sum(1 for cue in cues if cue in text)), 2)
            for key, cues in cue_groups.items()
        }
        persona_traits = self.personality.initiative_traits()
        traits = {
            key: round(0.4 * constitution_traits[key] + 0.6 * persona_traits[key], 2)
            for key in constitution_traits
        }
        return {
            "identity_version": identity.version if identity else 0,
            "display_name": identity.display_name if identity else "Aethel",
            "traits": traits,
            "basis": "Weights combine the persisted constitution with the provider-independent personality profile and directly affect initiative ranking.",
            "not_human_emotion": True,
        }

    def _context(self) -> dict[str, Any]:
        goals = [
            item for item in self.storage.list_goals(self.agent_id, 200)
            if item["status"] in {"active", "paused", "blocked"}
        ]
        memories = [
            item for item in self.storage.list_memories(self.agent_id, 200)
            if item["valid_to"] is None and item["assertion_kind"] == "preference"
        ]
        state = self.storage.get_internal_state(self.agent_id) or {}
        personality_state = self.personality.current_state().get("state", "playful")
        experiences = [
            event for event in self._events(1000)
            if event["event_type"] == "learning.outcome_recorded"
        ][:30]
        negative = sum(1 for event in experiences if event["payload"].get("accepted") is False)
        readiness = 0.9 if state.get("operational_status", "available") == "available" else 0.3
        readiness -= min(0.35, max(0, len(goals) - 2) * 0.04)
        readiness -= min(0.25, negative * 0.05)
        return {
            "goals": goals,
            "memories": memories,
            "interests": self._current_interests(),
            "personality": self.personality_profile()["traits"],
            "personality_state": personality_state,
            "state": state,
            "readiness": max(0.0, min(1.0, readiness)),
            "experience_count": len(experiences),
            "negative_outcomes": negative,
        }

    def _score(self, signal: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        text = f"{signal['title']} {signal['summary']} {signal.get('category', '')}"
        interest_matches = [
            (self._similarity(text, item["label"]) * float(item.get("weight", 0.3)), item)
            for item in context["interests"]
        ]
        best_interest = max(interest_matches, key=lambda row: row[0], default=(0.0, None))
        interest_score = min(1.0, best_interest[0])
        goal_relevance = max(
            (
                self._similarity(text, f"{goal['title']} {goal['description']}")
                for goal in context["goals"]
            ),
            default=0.0,
        )
        preference_relevance = max(
            (
                self._similarity(text, f"{memory['subject']} {memory['predicate']} {memory['value']}")
                * float(memory["confidence"])
                for memory in context["memories"]
            ),
            default=0.0,
        )
        traits = context["personality"]
        evidence_state = signal.get("evidence_state", "hypothesis")
        personality_alignment = 0.25 + 0.25 * traits.get("exploration", 0.2)
        if evidence_state not in {"runtime_observation", "question_recorded"}:
            personality_alignment += 0.25 * traits.get("truthfulness", 0.2)
        if signal.get("local_only", False):
            personality_alignment += 0.15 * traits.get("locality", 0.2)
        if signal.get("risk", 0.0) > 0 or signal.get("requires_authorization"):
            personality_alignment += 0.15 * traits.get("user_agency", 0.2)
            personality_alignment += 0.15 * traits.get("reversibility", 0.2)
        personality_alignment = min(1.0, personality_alignment)
        utility = min(1.0, float(signal.get("utility", 0.4)) + 0.18 * goal_relevance + 0.12 * preference_relevance)
        curiosity = min(1.0, float(signal.get("curiosity", 0.45)) + 0.08 * traits.get("exploration", 0.2))
        risk = min(1.0, max(0.0, float(signal.get("risk", 0.0))))
        readiness = context["readiness"]
        weighted = (
            0.24 * utility
            + 0.20 * curiosity
            + 0.24 * interest_score
            + 0.16 * personality_alignment
            + 0.08 * goal_relevance
            + 0.08 * readiness
        )
        personality_state, state_influence = self.personality.initiative_adjustment(
            str(signal.get("category", "")), risk, context.get("personality_state")
        )
        priority = round(max(0.0, min(1.0, (weighted + state_influence) * (1.0 - 0.25 * risk))), 3)
        reasons = [
            f"utilidade estimada {utility:.2f}",
            f"curiosidade computacional {curiosity:.2f}",
            f"alinhamento com a constituição {personality_alignment:.2f}",
            f"prontidão operacional {readiness:.2f}",
        ]
        if best_interest[1] and interest_score > 0:
            reasons.append(f"interesse relacionado: {best_interest[1]['label']}")
        if goal_relevance > 0.25:
            reasons.append("relaciona-se a um objetivo persistente")
        if preference_relevance > 0.25:
            reasons.append("alinha-se a uma preferência explícita armazenada")
        evidence_text = {
            "question_recorded": "Existe uma pergunta persistida; a resposta ainda é desconhecida.",
            "runtime_observation": "Há um evento operacional registrado; a causa ainda não foi demonstrada.",
            "metadata_only": "Há apenas metadados públicos; nenhum código ou pacote foi testado.",
            "observed_limitation": "A limitação está registrada; a solução é uma hipótese.",
            "observed_configuration": "A configuração foi observada; o benefício sugerido ainda é hipótese.",
            "health_observation": "Há um indicador local de saúde; a causa ainda precisa ser investigada.",
        }.get(evidence_state, f"Base atual: {evidence_state}; isso ainda não comprova a hipótese.")
        presentation_parts = [evidence_text]
        traits = context["personality"]
        if best_interest[1] and interest_score > 0:
            presentation_parts.append(f"Priorizei porque se relaciona ao interesse persistente ‘{best_interest[1]['label']}’.")
        if goal_relevance > 0.25:
            presentation_parts.append("Também se conecta a um objetivo ativo.")
        if signal.get("requires_authorization"):
            if traits.get("user_agency", 0.0) >= 0.5:
                presentation_parts.append("Você decide se isso deve avançar; esta sugestão não autoriza pesquisa externa, download, instalação nem mudança de permissões.")
            else:
                presentation_parts.append("A etapa externa requer autorização explícita antes de pesquisa, download, instalação ou mudança de permissões.")
        else:
            if traits.get("reversibility", 0.0) >= 0.4:
                presentation_parts.append("O plano, se iniciado, limita-se a revisão interna reversível.")
            else:
                presentation_parts.append("O plano, se iniciado, permanece em revisão interna sem efeitos externos.")
        return {
            **signal,
            "priority": priority,
            "score_breakdown": {
                "utility": round(utility, 3),
                "curiosity": round(curiosity, 3),
                "interest": round(interest_score, 3),
                "goal_relevance": round(goal_relevance, 3),
                "preference_relevance": round(preference_relevance, 3),
                "personality_alignment": round(personality_alignment, 3),
                "resource_readiness": round(readiness, 3),
                "risk": round(risk, 3),
                "personality_state": personality_state,
                "state_influence": round(state_influence, 3),
            },
            "reasons": reasons,
            "presentation": " ".join(presentation_parts),
            "interest_match": best_interest[1]["label"] if best_interest[1] and interest_score > 0 else "",
        }

    def _collect_signals(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        signals: list[dict[str, Any]] = []
        for question in self.curiosity.open_questions(30):
            signals.append({
                "title": f"Examinar pergunta em aberto: {question['question'][:100]}",
                "summary": question["question"],
                "category": "knowledge_gap",
                "source": question.get("source", "curiosity_ledger"),
                "source_event_id": question["event_id"],
                "evidence_state": "question_recorded",
                "hypothesis": f"Uma investigação local pode esclarecer: {question['question']}",
                "utility": 0.60,
                "curiosity": 0.82,
                "risk": 0.05,
                "local_only": True,
                "auto_allowed": True,
                "requires_authorization": ["pesquisa externa ou download, se necessários"],
            })

        for event in events:
            kind = event["event_type"]
            payload = event["payload"]
            if kind == "evolution.observation":
                category = str(payload.get("category", "capability_limit"))
                summary = str(payload.get("summary", "A limitation was recorded."))[:800]
                signals.append({
                    "title": f"Investigar limitação: {category}",
                    "summary": summary,
                    "category": category,
                    "source": str(payload.get("source", "evolution")),
                    "source_event_id": event["event_id"],
                    "evidence_state": "runtime_observation",
                    "hypothesis": f"Uma análise da evidência pode apontar uma melhoria para {category}.",
                    "utility": 0.78,
                    "curiosity": 0.68,
                    "risk": 0.05,
                    "local_only": True,
                    "auto_allowed": True,
                    "requires_authorization": [],
                })
            elif kind == "evolution.update_candidate":
                package = str(payload.get("package", "dependency"))
                latest = str(payload.get("version", "unknown"))
                signals.append({
                    "title": f"Avaliar atualização de {package} para {latest}",
                    "summary": f"Pin atual {payload.get('installed_pin', 'unknown')}; versão informada pelo PyPI {latest}; licença informada {payload.get('license_reported', 'unknown')}.",
                    "category": "dependency_update",
                    "source": "pypi_metadata",
                    "source_event_id": event["event_id"],
                    "evidence_state": "metadata_only",
                    "hypothesis": f"A versão {latest} pode conter uma melhoria útil para {package}; isso ainda precisa ser verificado.",
                    "utility": 0.58,
                    "curiosity": 0.52,
                    "risk": 0.50,
                    "local_only": False,
                    "auto_allowed": False,
                    "requires_authorization": ["baixar/verificar artefato", "instalar dependência", "revisar licença"],
                })
            elif kind == "evolution.technology_candidates":
                topic = str(payload.get("topic", "technology"))
                candidates = payload.get("candidates", [])
                names = [str(item.get("name", "")) for item in candidates[:3] if isinstance(item, dict)]
                if names:
                    signals.append({
                        "title": f"Comparar tecnologias de {topic}",
                        "summary": "Metadados do GitHub: " + ", ".join(names),
                        "category": f"technology_{topic}",
                        "source": "github_repository_metadata",
                        "source_event_id": event["event_id"],
                        "evidence_state": "metadata_only",
                        "hypothesis": f"Uma comparação de compatibilidade e manutenção pode identificar opções para {topic}.",
                        "utility": 0.54,
                        "curiosity": 0.82,
                        "risk": 0.10,
                        "local_only": True,
                        "auto_allowed": True,
                        "requires_authorization": ["clonar, instalar ou executar qualquer candidato"],
                    })
            elif kind == "evolution.experiment_comparison":
                test_status = str(payload.get("status", "unknown"))
                signals.append({
                    "title": "Revisar comparação de experimento isolado",
                    "summary": (
                        f"Status {test_status}; testes-base {payload.get('baseline_tests', 'unknown')}; "
                        f"testes candidatos {payload.get('candidate_tests', 'unknown')}; "
                        f"diferença de duração {payload.get('duration_delta_seconds', 'unknown')} s."
                    ),
                    "category": "test_comparison_review",
                    "source": "verified_sandbox_test_record",
                    "source_event_id": event["event_id"],
                    "evidence_state": "sandbox_tests_passed" if test_status == "validated" else "sandbox_tests_failed_or_incomparable",
                    "hypothesis": "Passar esta suíte demonstra apenas os testes executados; não prova qualidade geral ou ausência de regressões não cobertas.",
                    "utility": 0.62,
                    "curiosity": 0.42,
                    "risk": 0.02,
                    "local_only": True,
                    "auto_allowed": True,
                    "requires_authorization": [],
                })

        if not getattr(self.evolution.sandbox, "verified", False):
            signals.append({
                "title": "Definir uma sandbox de sistema verificável",
                "summary": "A validação e promoção de código experimental permanecem bloqueadas sem isolamento de sistema operacional.",
                "category": "sandbox_capability",
                "source": "evolution_policy",
                "source_event_id": "sandbox-unconfigured",
                "evidence_state": "observed_limitation",
                "hypothesis": "Um runner de sandbox auditável permitiria testar propostas sem executá-las no ambiente ativo.",
                "utility": 0.70,
                "curiosity": 0.55,
                "risk": 0.70,
                "local_only": True,
                "auto_allowed": False,
                "requires_authorization": ["alterações de sistema", "provisionamento de sandbox"],
            })
        if self.provider_name in {"offline", ""}:
            signals.append({
                "title": "Avaliar opções de inteligência local",
                "summary": "Nenhum provedor de modelo está configurado; memória e objetivos continuam disponíveis em modo local.",
                "category": "local_intelligence",
                "source": "runtime_configuration",
                "source_event_id": "provider-offline",
                "evidence_state": "observed_configuration",
                "hypothesis": "Uma opção local compatível poderia ampliar a interpretação sem transmitir dados a um serviço remoto.",
                "utility": 0.58,
                "curiosity": 0.62,
                "risk": 0.40,
                "local_only": True,
                "auto_allowed": False,
                "requires_authorization": ["selecionar e baixar modelo", "consumo de disco e RAM"],
            })
        state = self.storage.get_internal_state(self.agent_id) or {}
        if state.get("operational_status") == "degraded":
            signals.append({
                "title": "Investigar estado operacional degradado",
                "summary": "; ".join(state.get("notes", [])[:4])[:800],
                "category": "operational_health",
                "source": "internal_state",
                "source_event_id": str(state.get("updated_at", "health-state")),
                "evidence_state": "health_observation",
                "hypothesis": "Uma revisão dos indicadores locais pode esclarecer o que está degradado.",
                "utility": 0.90,
                "curiosity": 0.52,
                "risk": 0.02,
                "local_only": True,
                "auto_allowed": True,
                "requires_authorization": [],
            })
        return signals

    @staticmethod
    def _fingerprint(signal: dict[str, Any]) -> str:
        basis = f"{signal['category']}|{signal['title']}"
        if signal.get("source") == "github_repository_metadata":
            basis += f"|{signal.get('summary', '')}"
        basis = basis.casefold()
        return hashlib.sha256(" ".join(basis.split()).encode("utf-8")).hexdigest()

    @staticmethod
    def _events_due(events: list[dict[str, Any]], event_type: str, interval_hours: int) -> bool:
        latest = next((event for event in events if event["event_type"] == event_type), None)
        if latest is None:
            return True
        last_sequence = int(latest.get("sequence", 0))
        signal_events = {
            "curiosity.question",
            "evolution.observation",
            "evolution.update_candidate",
            "evolution.technology_candidates",
            "evolution.experiment_comparison",
            "evolution.staged_release_validation",
            "learning.outcome_recorded",
            "initiative.interest_saved",
        }
        for event in events:
            if int(event.get("sequence", 0)) <= last_sequence:
                continue
            if event["event_type"] in signal_events:
                return True
            if event["event_type"] == "goal.created" and event["payload"].get("origin") == "user":
                return True
            if (
                event["event_type"] == "memory.recorded"
                and event["payload"].get("assertion_kind") == "preference"
            ):
                return True
        try:
            occurred = datetime.fromisoformat(latest["occurred_at"])
            if occurred.tzinfo is None:
                occurred = occurred.replace(tzinfo=timezone.utc)
            return datetime.now(timezone.utc) - occurred >= timedelta(hours=interval_hours)
        except ValueError:
            return True

    @staticmethod
    def _created_last_day(events: list[dict[str, Any]], event_type: str) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(days=1)
        count = 0
        for event in events:
            if event["event_type"] != event_type:
                continue
            try:
                occurred = datetime.fromisoformat(event["occurred_at"])
                if occurred.tzinfo is None:
                    occurred = occurred.replace(tzinfo=timezone.utc)
                count += occurred >= cutoff
            except ValueError:
                continue
        return count

    def _all_suggestions(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        latest_status: dict[str, str] = {}
        for event in events:
            if event["event_type"] == "initiative.suggestion_state_changed":
                latest_status.setdefault(event["payload"].get("suggestion_id", ""), event["payload"].get("status", "proposed"))
        suggestions = []
        for event in events:
            if event["event_type"] != "initiative.suggestion_created":
                continue
            payload = event["payload"]
            suggestions.append({**payload, "event_id": event["event_id"], "created_at": event["occurred_at"], "status": latest_status.get(payload["suggestion_id"], "proposed")})
        return suggestions

    def _all_projects(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        projects: dict[str, dict[str, Any]] = {}
        latest_updates: dict[str, dict[str, Any]] = {}
        for event in events:
            payload = event["payload"]
            if event["event_type"] == "initiative.project_started":
                projects.setdefault(payload["initiative_id"], {**payload, "created_at": event["occurred_at"]})
            elif event["event_type"] in {"initiative.project_updated", "initiative.project_reported"}:
                initiative_id = payload.get("initiative_id", "")
                latest_updates.setdefault(initiative_id, payload | {"updated_at": event["occurred_at"]})
        for initiative_id, update in latest_updates.items():
            projects[initiative_id].update(update)
        return list(projects.values())

    def _start_project(self, suggestion: dict[str, Any], *, automatic: bool) -> dict[str, Any]:
        with self._state_lock:
            current = next(
                (
                    item for item in self._all_suggestions(self._events(1000))
                    if item["suggestion_id"] == suggestion["suggestion_id"]
                ),
                suggestion,
            )
            if current["status"] in {"accepted", "started_automatically"}:
                return next(
                    (project for project in self._all_projects(self._events(1000)) if project["suggestion_id"] == suggestion["suggestion_id"]),
                    {"suggestion_id": suggestion["suggestion_id"], "status": current["status"]},
                )
            if current["status"] == "dismissed":
                raise InitiativeError("dismissed suggestions cannot be started")
            return self._start_project_unlocked(current, automatic=automatic)

    def _start_project_unlocked(self, suggestion: dict[str, Any], *, automatic: bool) -> dict[str, Any]:
        initiative_id = str(uuid4())
        title = suggestion["title"][:180]
        auth = suggestion.get("requires_authorization", [])
        description = (
            f"Question/hypothesis: {suggestion['hypothesis']}\n"
            f"Current evidence classification: {suggestion['evidence_state']}.\n"
            f"Evidence summary: {suggestion['summary'][:1000]}\n"
            f"No external action is authorized by this plan. Additional authorization: {', '.join(auth) if auth else 'none identified'}."
        )
        goal = self.planner.create(
            title=f"Initiative: {title}",
            description=description,
            priority=max(1, min(100, int(round(float(suggestion["priority"]) * 100)))),
            origin=GoalOrigin.SYSTEM,
        )
        payload = {
            "initiative_id": initiative_id,
            "suggestion_id": suggestion["suggestion_id"],
            "goal_id": goal.goal.goal_id,
            "title": title,
            "category": suggestion["category"],
            "source_event_id": suggestion.get("source_event_id", ""),
            "priority": suggestion["priority"],
            "evidence_state": suggestion["evidence_state"],
            "hypothesis": suggestion["hypothesis"],
            "requires_authorization": auth,
            "mode": "automatically_started_internal_plan" if automatic else "user_accepted_internal_plan",
            "status": "active",
        }
        self.storage.append_event(self.agent_id, "initiative.project_started", payload)
        self.storage.append_event(
            self.agent_id,
            "initiative.suggestion_state_changed",
            {
                "suggestion_id": suggestion["suggestion_id"],
                "status": "started_automatically" if automatic else "accepted",
                "initiative_id": initiative_id,
                "goal_id": goal.goal.goal_id,
            },
        )
        return payload

    def tick(self, *, force: bool = False) -> dict[str, int]:
        if not self._tick_lock.acquire(blocking=False):
            return {"suggestions_created": 0, "projects_started": 0}
        try:
            events = self._events(1000)
            if not force and not self._events_due(events, "initiative.scan_completed", self.SCAN_INTERVAL_HOURS):
                return {"suggestions_created": 0, "projects_started": 0}
            self._derive_preference_interests()
            recurrent_interests = self._refresh_recurrent_interests(events)
            events = self._events(1000)
            context = self._context()
            ranked = sorted(
                (self._score(signal, context) for signal in self._collect_signals(events)),
                key=lambda item: (item["priority"], item["title"]),
                reverse=True,
            )
            existing = {
                event["payload"].get("fingerprint")
                for event in events if event["event_type"] == "initiative.suggestion_created"
            }
            daily_suggestions = self._created_last_day(events, "initiative.suggestion_created")
            daily_autostarts = sum(
                1 for event in events
                if event["event_type"] == "initiative.project_started"
                and event["payload"].get("mode") == "automatically_started_internal_plan"
                and self._event_is_recent(event)
            )
            suggestions_created = 0
            projects_started = 0
            for candidate in ranked:
                fingerprint = self._fingerprint(candidate)
                if fingerprint in existing or daily_suggestions >= self.DAILY_SUGGESTION_LIMIT:
                    continue
                suggestion = {
                    **candidate,
                    "suggestion_id": str(uuid4()),
                    "fingerprint": fingerprint,
                    "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                }
                self.storage.append_event(self.agent_id, "initiative.suggestion_created", suggestion)
                existing.add(fingerprint)
                daily_suggestions += 1
                suggestions_created += 1
                if (
                    candidate["auto_allowed"]
                    and candidate["risk"] <= 0.10
                    and candidate["priority"] >= self.AUTOSTART_THRESHOLD
                    and daily_autostarts < self.DAILY_AUTOSTART_LIMIT
                ):
                    self._start_project(suggestion, automatic=True)
                    daily_autostarts += 1
                    projects_started += 1
            self.storage.append_event(
                self.agent_id,
                "initiative.scan_completed",
                {
                    "signals_considered": len(ranked),
                    "suggestions_created": suggestions_created,
                    "projects_started": projects_started,
                    "new_recurrent_interests": recurrent_interests,
                    "provider_used": False,
                    "external_actions": False,
                },
            )
            return {"suggestions_created": suggestions_created, "projects_started": projects_started}
        finally:
            self._tick_lock.release()

    @staticmethod
    def _event_is_recent(event: dict[str, Any]) -> bool:
        try:
            occurred = datetime.fromisoformat(event["occurred_at"])
            if occurred.tzinfo is None:
                occurred = occurred.replace(tzinfo=timezone.utc)
            return datetime.now(timezone.utc) - occurred < timedelta(days=1)
        except ValueError:
            return False

    def accept_suggestion(self, suggestion_id: str) -> dict[str, Any]:
        with self._state_lock:
            return self._accept_suggestion_unlocked(suggestion_id)

    def _accept_suggestion_unlocked(self, suggestion_id: str) -> dict[str, Any]:
        events = self._events(1000)
        suggestion = next(
            (item for item in self._all_suggestions(events) if item["suggestion_id"] == suggestion_id),
            None,
        )
        if suggestion is None:
            raise KeyError(suggestion_id)
        if suggestion["status"] == "dismissed":
            raise InitiativeError("dismissed suggestions cannot be started")
        if suggestion["status"] in {"accepted", "started_automatically"}:
            return next(
                (project for project in self._all_projects(events) if project["suggestion_id"] == suggestion_id),
                {"suggestion_id": suggestion_id, "status": suggestion["status"]},
            )
        return self._start_project(suggestion, automatic=False)

    def dismiss_suggestion(self, suggestion_id: str, reason: str = "") -> str:
        with self._state_lock:
            return self._dismiss_suggestion_unlocked(suggestion_id, reason)

    def _dismiss_suggestion_unlocked(self, suggestion_id: str, reason: str = "") -> str:
        suggestion = next(
            (item for item in self._all_suggestions(self._events(1000)) if item["suggestion_id"] == suggestion_id),
            None,
        )
        if suggestion is None:
            raise KeyError(suggestion_id)
        if suggestion["status"] != "proposed":
            raise InitiativeError("only a pending suggestion can be dismissed")
        return self.storage.append_event(
            self.agent_id,
            "initiative.suggestion_state_changed",
            {"suggestion_id": suggestion_id, "status": "dismissed", "reason": reason.strip()[:300]},
        )

    def report_project(self, initiative_id: str, outcome: str, evidence_note: str = "") -> str:
        project = next(
            (item for item in self._all_projects(self._events(1000)) if item["initiative_id"] == initiative_id),
            None,
        )
        if project is None:
            raise KeyError(initiative_id)
        if not outcome.strip():
            raise ValueError("outcome is required")
        return self.storage.append_event(
            self.agent_id,
            "initiative.project_reported",
            {
                "initiative_id": initiative_id,
                "outcome": outcome.strip()[:1000],
                "evidence_note": evidence_note.strip()[:1000],
                "evidence_state": "user_reported_unverified",
                "status": "completed",
            },
        )

    def status(self) -> dict[str, Any]:
        events = self._events(1000)
        all_suggestions = self._all_suggestions(events)
        projects = self._all_projects(events)
        return {
            "personality": self.personality_profile(),
            "interests": self._current_interests(),
            "active_projects": [item for item in projects if item.get("status") == "active"][:30],
            "completed_projects": [item for item in projects if item.get("status") == "completed"][:20],
            "suggestions": [item for item in all_suggestions if item["status"] == "proposed"][:30],
            "recent_suggestions": all_suggestions[:30],
            "demonstrated_test_evidence": [
                {
                    "event_id": event["event_id"],
                    "event_type": event["event_type"],
                    "occurred_at": event["occurred_at"],
                    "status": event["payload"].get("status", "unknown"),
                    "summary": event["payload"],
                }
                for event in events
                if event["event_type"] in {"evolution.experiment_comparison", "evolution.staged_release_validation"}
            ][:20],
            "latest_scan": next(
                (event["occurred_at"] for event in events if event["event_type"] == "initiative.scan_completed"),
                None,
            ),
            "limits": {
                "daily_suggestion_limit": self.DAILY_SUGGESTION_LIMIT,
                "daily_automatic_internal_projects": self.DAILY_AUTOSTART_LIMIT,
                "external_actions_automatic": False,
                "human_emotion_modeled": False,
            },
        }
