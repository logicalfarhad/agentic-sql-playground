import { Table } from './ui/table';

/** The shadcn table in a scroll area that the keyboard can reach; its own scroll area cannot be focused. */
export const ScrollTable = ({ label, ...props }: { label: string } & React.ComponentProps<typeof Table>) => (
  <div className="overflow-x-auto *:data-[slot=table-container]:overflow-visible" tabIndex={0} role="region" aria-label={label}>
    <Table {...props} />
  </div>
);
