#!/bin/bash
# Start multiple RQ workers for different queues

# Colors for output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Starting RQ Workers...${NC}"

# Start worker for Sentinel downloads
echo -e "${YELLOW}Starting Sentinel Download Worker...${NC}"
python worker.py --queue sentinel_download --name worker-sentinel &
SENTINEL_PID=$!

# Start worker for RS preprocessing
echo -e "${YELLOW}Starting RS Preprocessing Worker...${NC}"
python worker.py --queue rs_preprocessing --name worker-rs-preprocessing &
RS_PREPROCESSING_PID=$!

# Start worker for Rice training
echo -e "${YELLOW}Starting Rice Training Worker...${NC}"
python worker.py --queue rice_training --name worker-rice-training &
RICE_TRAINING_PID=$!

# Start worker for Rice inference
echo -e "${YELLOW}Starting Rice Inference Worker...${NC}"
python worker.py --queue rice_inference --name worker-rice-inference &
RICE_INFERENCE_PID=$!

# Start default worker for other jobs
echo -e "${YELLOW}Starting Default Worker...${NC}"
python worker.py --queue default --name worker-default &
DEFAULT_PID=$!

echo -e "${GREEN}All workers started!${NC}"
echo "PIDs:"
echo "  Sentinel Download: $SENTINEL_PID"
echo "  RS Preprocessing: $RS_PREPROCESSING_PID"
echo "  Rice Training: $RICE_TRAINING_PID"
echo "  Rice Inference: $RICE_INFERENCE_PID"
echo "  Default: $DEFAULT_PID"
echo ""
echo "To stop workers, run: kill $SENTINEL_PID $RS_PREPROCESSING_PID $RICE_TRAINING_PID $RICE_INFERENCE_PID $DEFAULT_PID"

# Save PIDs to file
echo "$SENTINEL_PID $RS_PREPROCESSING_PID $RICE_TRAINING_PID $RICE_INFERENCE_PID $DEFAULT_PID" > .worker_pids

# Wait for all workers
wait




