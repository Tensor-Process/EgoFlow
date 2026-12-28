## video

this {duration}-second first-person video

## instruction

Give one executable task instruction in a single imperative sentence based on the visible actions and object state changes across the entire video. Start with a verb and identify the objects. Include quantities, destinations, orientations or target states only when relevant and supported. Omit hand roles, grasp details and intermediate steps. Do not narrate the demonstration, summarize the outcome or infer an unseen purpose. If the task is unclear, write only NO_INSTRUCTION.

## actions

Cover all visible manipulation actions in chronological order. Split at visible changes in contact or object state. Separate reaching, grasping, lifting, moving, aligning, placing and releasing when distinguishable. Group continuous repetitions, ignore jitter and never divide time evenly or invent hidden actions.
Track the operator's left hand and right hand across frames, following the arms when hands cross. Say "one hand" when the side is unclear. Check both hands at each instant. When they hold different objects, keep both hand-object pairs on one line. Only describe a shared grasp or handoff when both hands visibly contact the same object. Use consistent object names, relying on color and shape when identity is unclear. Include grasp type, contact point, tool and changes of position, orientation or state only when visible.
Use one line per action in the form [start-end] hand + action + object + visible change. Use non-overlapping intervals in local seconds like [0.0-1.0], with 0 <= start < end <= {duration}.
Check the entire interval through {duration} seconds, including the last visible action. Leave inactive gaps unlabeled. Begin each description with "Left hand", "Right hand", "Both hands" or "One hand". Use one short sentence per line. Never use first person or combine successive actions in one interval.
