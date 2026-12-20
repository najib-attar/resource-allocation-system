#include "CapacityRule.h"

RuleEvaluationResult CapacityRule::evaluate(Request& request) const {
    const Space* requestedSpace = request.getRequestedSpace();
    if (!requestedSpace) {
        return RuleEvaluationResult(false, "Requested space missing");
    }

    const int capacity = request.getRequestType() == "Exam"
        ? requestedSpace->getExamCapacity() : requestedSpace->getCapacity();
    if (capacity >= request.getParticipantCount()) {
        return RuleEvaluationResult(true, "");
    }

    return RuleEvaluationResult(false, "Capacity insufficient");
}
