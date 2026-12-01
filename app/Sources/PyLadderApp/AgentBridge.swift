import PyLadderAgent
import PyLadderProject

/// The session already exposes exactly what the agent may reach; this states
/// that the two agree, without either module importing the other.
extension ProjectSession: AgentWorkspace {}
