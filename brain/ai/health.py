"""
brain/ai/health.py

Centralized provider health and availability manager.
"""
import time
from enum import Enum, auto
from dataclasses import dataclass, field
from typing import Dict, Optional

class HealthState(Enum):
    HEALTHY = auto()
    DEGRADED = auto()
    RATE_LIMITED = auto()
    AUTH_ERROR = auto()
    UNAVAILABLE = auto()
    OFFLINE = auto()
    UNKNOWN = auto()

@dataclass
class ProviderStats:
    success_count: int = 0
    failure_count: int = 0
    total_latency: float = 0.0
    recent_latencies: list = field(default_factory=list)
    ewma_success_rate: float = 1.0
    fastest_latency: float = float('inf')
    slowest_latency: float = 0.0
    
    @property
    def average_latency(self) -> float:
        if self.success_count == 0:
            return 0.0
        return self.total_latency / self.success_count

    @property
    def p95_latency(self) -> float:
        if not self.recent_latencies:
            return 0.0
        sorted_lats = sorted(self.recent_latencies)
        idx = int(len(sorted_lats) * 0.95)
        if idx >= len(sorted_lats):
            idx = len(sorted_lats) - 1
        return sorted_lats[idx]

    def add_latency(self, latency: float):
        self.recent_latencies.append(latency)
        if len(self.recent_latencies) > 20:
            self.recent_latencies.pop(0)
        
        if latency < self.fastest_latency:
            self.fastest_latency = latency
        if latency > self.slowest_latency:
            self.slowest_latency = latency

    def update_success_rate(self, is_success: bool):
        alpha = 0.2
        val = 1.0 if is_success else 0.0
        if self.success_count + self.failure_count <= 1:
            self.ewma_success_rate = val
        else:
            self.ewma_success_rate = (alpha * val) + ((1.0 - alpha) * self.ewma_success_rate)

@dataclass
class ProviderHealth:
    name: str
    capabilities: Dict[str, bool]
    state: HealthState = HealthState.UNKNOWN
    last_success: float = 0.0
    last_failure: float = 0.0
    cooldown_until: float = 0.0
    consecutive_failures: int = 0
    last_failure_type: str = ""
    rate_limit_info: str = "Exact remaining quota is not exposed by this provider."
    stats: Dict[str, ProviderStats] = field(default_factory=dict)
    
    def record_success(self, task_type: str, latency: float):
        self.state = HealthState.HEALTHY
        self.last_success = time.time()
        self.cooldown_until = 0.0
        self.consecutive_failures = 0
        
        if task_type not in self.stats:
            self.stats[task_type] = ProviderStats()
        
        self.stats[task_type].success_count += 1
        self.stats[task_type].total_latency += latency
        self.stats[task_type].add_latency(latency)
        self.stats[task_type].update_success_rate(True)
        
    def record_failure(self, task_type: str, failure_type: str, cooldown_seconds: float = 60.0):
        self.last_failure = time.time()
        self.last_failure_type = failure_type
        self.consecutive_failures += 1
        
        if task_type not in self.stats:
            self.stats[task_type] = ProviderStats()
        self.stats[task_type].failure_count += 1
        self.stats[task_type].update_success_rate(False)
        
        # Adaptive cooldown
        multiplier = 2 ** (self.consecutive_failures - 1)
        scaled_cooldown = min(cooldown_seconds * multiplier, 900.0) # max 15 minutes
        
        failure_lower = failure_type.lower()
        if (
            "auth" in failure_lower
            or "401" in failure_type
            or "403" in failure_type
            or "402" in failure_type
            or "payment_required" in failure_lower
            or "model_not_found" in failure_lower
        ):
            self.state = HealthState.AUTH_ERROR
            self.cooldown_until = time.time() + 900 # Hard 15 min hold for auth/billing/invalid-model errors
        elif "rate" in failure_type.lower() or "429" in failure_type:
            self.state = HealthState.RATE_LIMITED
            self.cooldown_until = time.time() + scaled_cooldown
        elif "timeout" in failure_type.lower():
            self.state = HealthState.DEGRADED
            self.cooldown_until = time.time() + scaled_cooldown
        elif "quota" in failure_type.lower():
            self.state = HealthState.RATE_LIMITED
            self.cooldown_until = time.time() + 3600 # 1 hour for hard quota exhaustion
        else:
            self.state = HealthState.UNAVAILABLE
            self.cooldown_until = time.time() + scaled_cooldown
            
    def is_available(self) -> bool:
        if self.state == HealthState.HEALTHY:
            return True
        return False

class ProviderHealthManager:
    def __init__(self):
        self.providers: Dict[str, ProviderHealth] = {}
        
    def register_provider(self, name: str, capabilities: Dict[str, bool]):
        if name not in self.providers:
            self.providers[name] = ProviderHealth(name=name, capabilities=capabilities, state=HealthState.HEALTHY)
            
    def get_health(self, name: str) -> Optional[ProviderHealth]:
        return self.providers.get(name)
        
    def record_success(self, name: str, task_type: str, latency: float):
        if name in self.providers:
            self.providers[name].record_success(task_type, latency)
            
    def record_failure(self, name: str, task_type: str, error: Exception):
        if name in self.providers:
            err_str = str(error).lower()
            failure_type = "server_error"
            cooldown = 60.0
            
            if "rate" in err_str or "429" in err_str:
                failure_type = "rate_limit"
                cooldown = 60.0 
            elif (
                "auth" in err_str
                or "key" in err_str
                or "401" in err_str
                or "403" in err_str
                or "402" in err_str
                or "payment_required" in err_str
                or "model_not_found" in err_str
            ):
                failure_type = "authentication_failure"
            elif "timeout" in err_str:
                failure_type = "timeout"
            elif "connect" in err_str or "network" in err_str or "socket" in err_str:
                failure_type = "connection_error"
            elif not err_str or err_str.isspace():
                failure_type = "unknown_error"
                
            self.providers[name].record_failure(task_type, failure_type, cooldown)
