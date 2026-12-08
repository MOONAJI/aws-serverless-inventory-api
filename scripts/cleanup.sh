#!/usr/bin/env bash
# Deletes every AWS resource created for this project. Lab-provided resources
# (MonolithicAppServer, supplierdb, PipelineRole, LabVPC) are not touched.
#
# Usage:  bash scripts/cleanup.sh
# Needs:  AWS CLI with the current lab credentials, region us-east-1.
set -uo pipefail
export AWS_PAGER=""
REGION=${AWS_REGION:-us-east-1}
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
BUCKET=${BUCKET:-inventory-items-$ACCOUNT_ID}
CLUSTER=inventory-cluster
SERVICE=inventory-api

echo "Account: $ACCOUNT_ID  Region: $REGION"
echo "Will delete: ECS $CLUSTER/$SERVICE, task definitions inventory-api, ALB inventory-alb,"
echo "             target group inventory-tg, SGs inventory-alb-sg/inventory-task-sg,"
echo "             ECR inventory-api, S3 $BUCKET, log group /ecs/inventory-api"
read -r -p "Type DELETE to continue: " answer
[ "$answer" = "DELETE" ] || { echo "Cancelled."; exit 1; }

step() { printf '\n== %s ==\n' "$1"; }

step "ECS service"
aws ecs update-service --cluster $CLUSTER --service $SERVICE --desired-count 0 --query 'service.desiredCount' 2>/dev/null
aws ecs delete-service --cluster $CLUSTER --service $SERVICE --force --query 'service.status' 2>/dev/null
aws ecs wait services-inactive --cluster $CLUSTER --services $SERVICE 2>/dev/null && echo "service inactive"

step "ECS task definitions"
for td in $(aws ecs list-task-definitions --family-prefix inventory-api --query 'taskDefinitionArns[]' --output text); do
  aws ecs deregister-task-definition --task-definition "$td" --query 'taskDefinition.status'
  aws ecs delete-task-definitions --task-definitions "$td" --query 'taskDefinitions[].status' 2>/dev/null || true
done

step "ECS cluster"
aws ecs delete-cluster --cluster $CLUSTER --query 'cluster.status' 2>/dev/null

step "Load balancer"
ALB_ARN=$(aws elbv2 describe-load-balancers --names inventory-alb --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null)
if [ -n "$ALB_ARN" ] && [ "$ALB_ARN" != "None" ]; then
  aws elbv2 delete-load-balancer --load-balancer-arn "$ALB_ARN"
  aws elbv2 wait load-balancers-deleted --load-balancer-arns "$ALB_ARN" && echo "load balancer deleted"
fi

step "Target group"
TG_ARN=$(aws elbv2 describe-target-groups --names inventory-tg --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null)
[ -n "$TG_ARN" ] && [ "$TG_ARN" != "None" ] && aws elbv2 delete-target-group --target-group-arn "$TG_ARN" && echo "target group deleted"

step "Security groups (retried while network interfaces are released)"
for name in inventory-task-sg inventory-alb-sg; do
  SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values=$name --query 'SecurityGroups[0].GroupId' --output text)
  [ -z "$SG" ] || [ "$SG" = "None" ] && continue
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    if aws ec2 delete-security-group --group-id "$SG" 2>/dev/null; then echo "$name deleted"; break; fi
    echo "$name still in use, retrying in 15s ($attempt/10)"; sleep 15
  done
done

step "ECR repository"
aws ecr delete-repository --repository-name inventory-api --force --query 'repository.repositoryName' 2>/dev/null

step "S3 bucket"
aws s3 rm "s3://$BUCKET" --recursive 2>/dev/null
aws s3 rb "s3://$BUCKET" 2>/dev/null && echo "bucket deleted"

step "CloudWatch log group"
aws logs delete-log-group --log-group-name /ecs/inventory-api 2>/dev/null && echo "log group deleted"

step "Check what is left (all lists should be empty)"
aws ecs list-clusters --query "clusterArns[?contains(@, '$CLUSTER')]"
aws elbv2 describe-load-balancers --query "LoadBalancers[?LoadBalancerName=='inventory-alb'].LoadBalancerName"
aws ec2 describe-security-groups --filters Name=group-name,Values=inventory-alb-sg,inventory-task-sg --query 'SecurityGroups[].GroupName'
aws ecr describe-repositories --query "repositories[?repositoryName=='inventory-api'].repositoryName"
aws s3api list-buckets --query "Buckets[?Name=='$BUCKET'].Name"
aws logs describe-log-groups --log-group-name-prefix /ecs/inventory-api --query 'logGroups[].logGroupName'
echo "Cleanup finished."
