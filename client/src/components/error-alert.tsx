import { RotateCcw, TriangleAlert } from 'lucide-react';
import { Alert, AlertAction, AlertDescription } from './ui/alert';
import { Button } from './ui/button';

export const ErrorAlert = ({ message, onRetry }: { message: string; onRetry?: () => void }) => (
  <Alert variant="destructive" className="content-center py-3 pl-4 has-data-[slot=alert-action]:min-h-14 has-data-[slot=alert-action]:pr-32 pointer-coarse:min-h-16">
    <TriangleAlert aria-hidden />
    <AlertDescription className="[overflow-wrap:anywhere]">{message}</AlertDescription>
    {onRetry && <AlertAction className="top-1/2 right-3 -translate-y-1/2"><Button variant="outline" className="text-foreground" onClick={onRetry}><RotateCcw />Try again</Button></AlertAction>}
  </Alert>
);
